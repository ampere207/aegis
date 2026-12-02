"""Unified diff parsing and architectural impact detection."""
import re
from typing import Any, Dict, Iterable, List, Optional, Set

_DIFF_GIT_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")
# Counts are optional: "@@ -3 +3 @@" is valid for single-line hunks.
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

IMPACTFUL_PATTERNS = [
    r"auth", r"login", r"session", r"token", r"jwt", r"oauth", r"middleware", r"guard", r"permission", r"policy",
    r"rbac", r"acl", r"role", r"security", r"crypto", r"secret", r"identity", r"gateway", r"proxy", r"cors",
    r"csrf", r"api", r"route", r"controller", r"handler", r"service", r"config", r"settings", r"\.env",
    r"docker", r"compose", r"k8s", r"helm", r"terraform", r"iam", r"package\.json$", r"requirements.*\.txt$",
    r"pyproject\.toml$", r"go\.mod$", r"poetry\.lock$", r"package-lock\.json$",
]


class DiffService:
    """Parse unified diffs (as returned by GitHub with Accept: application/vnd.github.v3.diff)."""

    @staticmethod
    def parse_diff(diff_content: str) -> List[Dict[str, Any]]:
        files: List[Dict[str, Any]] = []
        current: Optional[Dict[str, Any]] = None
        old_line = new_line = 0

        def start_file(old_path: Optional[str], new_path: Optional[str]) -> Dict[str, Any]:
            f = {
                "path": new_path or old_path, "old_path": old_path, "status": "modified", "hunks": [],
                "added_lines": [], "removed_lines": [], "additions": 0, "deletions": 0, "binary": False,
            }
            files.append(f)
            return f

        rem_old = rem_new = 0  # lines still expected in the current hunk
        for line in diff_content.splitlines():
            if current is not None and current["hunks"] and (rem_old > 0 or rem_new > 0):
                hunk = current["hunks"][-1]
                if line.startswith("\\"):
                    hunk["lines"].append(line)  # "\ No newline at end of file"
                    continue
                hunk["lines"].append(line)
                if line.startswith("+"):
                    current["added_lines"].append(new_line)
                    current["additions"] += 1
                    new_line += 1
                    rem_new -= 1
                elif line.startswith("-"):
                    current["removed_lines"].append(old_line)
                    current["deletions"] += 1
                    old_line += 1
                    rem_old -= 1
                else:
                    old_line += 1
                    new_line += 1
                    rem_old -= 1
                    rem_new -= 1
                continue

            m = _DIFF_GIT_RE.match(line)
            if m:
                current = start_file(m.group(1), m.group(2))
                continue
            if line.startswith("--- "):
                if current is None or current["hunks"]:
                    current = start_file(None, None)
                path = line[4:].strip()
                if path == "/dev/null":
                    current["status"] = "added"
                elif path.startswith("a/"):
                    current["old_path"] = path[2:]
                continue
            if line.startswith("+++ ") and current is not None and not current["hunks"]:
                path = line[4:].strip()
                if path == "/dev/null":
                    current["status"] = "deleted"
                    current["path"] = current["old_path"]
                elif path.startswith("b/"):
                    current["path"] = path[2:]
                continue
            if current is None:
                continue
            if line.startswith("new file mode"):
                current["status"] = "added"
            elif line.startswith("deleted file mode"):
                current["status"] = "deleted"
            elif line.startswith("rename from "):
                current["old_path"] = line[len("rename from "):]
                current["status"] = "renamed"
            elif line.startswith("rename to "):
                current["path"] = line[len("rename to "):]
            elif line.startswith("Binary files"):
                current["binary"] = True
            else:
                hm = _HUNK_RE.match(line)
                if hm:
                    old_line, new_line = int(hm.group(1)), int(hm.group(3))
                    rem_old = int(hm.group(2)) if hm.group(2) is not None else 1
                    rem_new = int(hm.group(4)) if hm.group(4) is not None else 1
                    current["hunks"].append({
                        "old_start": old_line, "old_count": rem_old,
                        "start": new_line, "count": rem_new, "header": line, "lines": [],
                    })

        return [f for f in files if f.get("path")]

    @staticmethod
    def is_impactful_path(path: str) -> bool:
        p = path.lower()
        return any(re.search(pattern, p) for pattern in IMPACTFUL_PATTERNS)

    @staticmethod
    def get_architectural_impact(changed_files: List[Dict[str, Any]], structural_paths: Optional[Iterable[str]] = None) -> List[str]:
        """Files whose path suggests security relevance, plus files whose extracted structure changed."""
        structural: Set[str] = set(structural_paths or [])
        out = []
        for f in changed_files:
            if f["path"] in structural or DiffService.is_impactful_path(f["path"]):
                out.append(f["path"])
        return out

    @staticmethod
    def render_file_diff(f: Dict[str, Any], max_chars: int) -> str:
        header = f"--- {f.get('old_path') or f['path']}\n+++ {f['path']} ({f['status']}, +{f['additions']}/-{f['deletions']})\n"
        body = "\n".join(h["header"] + "\n" + "\n".join(h["lines"]) for h in f["hunks"])
        text = header + body
        return text if len(text) <= max_chars else text[:max_chars] + "\n[... hunk truncated]"
