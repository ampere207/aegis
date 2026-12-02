"""LangGraph reasoning workflow.

    architect ──► validate ──(parse error, retries left)──► architect
                     │
                     └──► END

`architect` asks the model for architectural findings over a prioritized graph summary. `validate`
parses and schema-checks the JSON; on failure the error is fed back for one corrective retry, and if
that still fails the workflow ends with no LLM findings instead of storing malformed output.
"""
import logging
from typing import Any, Dict, List, Optional, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph

from ...core.config import settings
from ..llm import INJECTION_GUARD, get_chat_model, parse_findings, response_text, wrap_untrusted

logger = logging.getLogger(__name__)

OUTPUT_SCHEMA = """Return ONLY a JSON array (no prose). Each element:
{"title": str, "description": str, "severity": "critical"|"high"|"medium"|"low"|"info",
 "type": "trust_boundary"|"privilege_propagation"|"attack_path"|"authorization"|"data_exposure"|"architectural"|"prompt_injection",
 "file_path": str|null, "line_start": int|null, "recommendation": str, "related_entities": [str]}
Return [] if you find nothing credible."""


class AgentState(TypedDict, total=False):
    repo_context: str
    graph_context: Any
    findings: List[Dict[str, Any]]
    analysis_depth: int
    mode: str  # "repository" | "pull_request"
    raw_response: str
    error: Optional[str]
    attempts: int


SYSTEM_PROMPTS = {
    "repository": (
        "You are a senior staff security architect performing an architectural security review of a codebase. "
        "You receive a summary of its security knowledge graph: entry points with detected authentication, "
        "call-graph reachability from routes to sensitive sinks, data-store and outbound-call sites, security "
        "controls, and findings already produced by deterministic rules.\n"
        "Focus on: insecure trust boundaries; privilege propagation (low-privilege paths reaching high-privilege "
        "resources); inconsistent or missing authorization; dangerous architectural assumptions; multi-step attack "
        "paths and their blast radius. Do not restate the deterministic findings; add insight they cannot (why it "
        "matters, chained impact, missing controls). Do not report generic advice or issues without evidence in the "
        "data. Reference real files and entity names from the data.\n"
    ),
    "pull_request": (
        "You are a senior security architect reviewing a pull request for architectural security impact. You "
        "receive the PR metadata, a structural delta (entities added/removed/changed, authentication changes), "
        "findings from deterministic rules on the changed code, the surrounding call graph, and the most relevant "
        "diff hunks. Focus on: changes to authentication/authorization, middleware or decorators; new or widened "
        "entry points; new paths to databases, command execution or outbound calls; trust-boundary changes; new "
        "dependencies or secret handling. Only report risks introduced or worsened by this change.\n"
    ),
}


class ReasoningWorkflow:
    def __init__(self, llm: Any = None):
        self.llm = llm or get_chat_model()

    async def architect(self, state: AgentState) -> Dict[str, Any]:
        mode = state.get("mode", "repository")
        attempts = state.get("attempts", 0) + 1
        system = SYSTEM_PROMPTS[mode] + "\n" + INJECTION_GUARD + "\n\n" + OUTPUT_SCHEMA
        context = state.get("repo_context") or ""
        if state.get("graph_context") and not context:
            context = str(state["graph_context"])
        user = f"Analyse the following material.\n\n{wrap_untrusted(context)}"
        if state.get("error"):
            user += (
                f"\n\nYour previous answer could not be parsed ({state['error']}). "
                "Respond again with ONLY the JSON array described in the instructions."
            )
        response = await self.llm.ainvoke([SystemMessage(content=system), HumanMessage(content=user)])
        return {"raw_response": response_text(response), "attempts": attempts, "error": None}

    async def validate(self, state: AgentState) -> Dict[str, Any]:
        try:
            return {"findings": parse_findings(state.get("raw_response", "")), "error": None}
        except ValueError as e:
            logger.warning(f"LLM output rejected (attempt {state.get('attempts')}): {e}")
            return {"findings": [], "error": str(e)[:300]}

    @staticmethod
    def _route_after_validate(state: AgentState) -> str:
        if state.get("error") and state.get("attempts", 0) <= settings.LLM_MAX_RETRIES:
            return "retry"
        return "done"

    def create_graph(self):
        workflow = StateGraph(AgentState)
        workflow.add_node("architect", self.architect)
        workflow.add_node("validate", self.validate)
        workflow.set_entry_point("architect")
        workflow.add_edge("architect", "validate")
        workflow.add_conditional_edges("validate", self._route_after_validate, {"retry": "architect", "done": END})
        return workflow.compile()

    # Backwards-compatible single-step entry point.
    async def analyze_architecture(self, state: AgentState) -> Dict[str, Any]:
        result = await self.run(state.get("repo_context") or str(state.get("graph_context", "")))
        return {"findings": result}

    async def run(self, context: str, mode: str = "repository") -> List[Dict[str, Any]]:
        if self.llm is None:
            return []
        final = await self.create_graph().ainvoke({"repo_context": context, "mode": mode, "attempts": 0, "findings": []})
        findings = final.get("findings") or []
        for f in findings:
            f["source"] = "llm"
        return findings
