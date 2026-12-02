'use client';

import React, { useEffect, useRef } from 'react';
import Editor from '@monaco-editor/react';

export interface Annotation {
  line: number;
  endLine?: number;
  message: string;
  type: 'security' | 'api' | 'auth' | 'info';
}

interface MonacoIntelligenceViewProps {
  code: string;
  language: string;
  annotations: Annotation[];
  revealLine?: number | null;
  path?: string;
}

const LANG_MAP: Record<string, string> = { python: 'python', typescript: 'typescript', tsx: 'typescript', javascript: 'javascript', go: 'go' };

export default function MonacoIntelligenceView({ code, language, annotations, revealLine, path }: MonacoIntelligenceViewProps) {
  const editorRef = useRef<any>(null);
  const monacoRef = useRef<any>(null);
  const decorationsRef = useRef<any>(null);

  const apply = () => {
    const editor = editorRef.current;
    const monaco = monacoRef.current;
    if (!editor || !monaco) return;
    const decorations = annotations.map((ann) => ({
      range: new monaco.Range(ann.line, 1, ann.endLine || ann.line, 1),
      options: {
        isWholeLine: true,
        className: ann.type === 'security' ? 'aegis-line-security' : ann.type === 'auth' ? 'aegis-line-auth' : 'aegis-line-api',
        glyphMarginClassName: ann.type === 'security' ? 'aegis-glyph-security' : 'aegis-glyph-api',
        hoverMessage: { value: ann.message },
        overviewRuler: { color: ann.type === 'security' ? '#ef4444' : '#3b82f6', position: monaco.editor.OverviewRulerLane.Right },
      },
    }));
    if (decorationsRef.current) decorationsRef.current.clear();
    decorationsRef.current = editor.createDecorationsCollection(decorations);
    if (revealLine) {
      editor.revealLineInCenter(revealLine);
      editor.setPosition({ lineNumber: revealLine, column: 1 });
    }
  };

  useEffect(apply, [annotations, revealLine, code]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="h-[640px] w-full border border-border rounded-xl overflow-hidden">
      <style>{`
        .aegis-line-security { background: rgba(239,68,68,0.12); }
        .aegis-line-auth { background: rgba(16,185,129,0.10); }
        .aegis-line-api { background: rgba(59,130,246,0.10); }
        .aegis-glyph-security { background: #ef4444; width: 4px !important; margin-left: 4px; border-radius: 2px; }
        .aegis-glyph-api { background: #3b82f6; width: 4px !important; margin-left: 4px; border-radius: 2px; }
      `}</style>
      <Editor
        height="100%"
        path={path}
        language={LANG_MAP[language] || language || 'plaintext'}
        value={code}
        theme="vs-dark"
        onMount={(editor, monaco) => {
          editorRef.current = editor;
          monacoRef.current = monaco;
          apply();
        }}
        options={{ readOnly: true, minimap: { enabled: true }, fontSize: 13, padding: { top: 12 }, glyphMargin: true, scrollBeyondLastLine: false }}
      />
    </div>
  );
}
