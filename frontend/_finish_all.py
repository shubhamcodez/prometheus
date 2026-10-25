"""One atomic patch of App.jsx for coding IDE + broken concurrent symbols."""
from pathlib import Path

p = Path(__file__).resolve().parent / "src" / "App.jsx"
body = p.read_text(encoding="utf-8").replace("\r\n", "\n")
changes = []

# timeline imports
if "latestTimelineMessage" not in body.split("from './timelineMemory'")[0]:
    body = body.replace(
        "import {\n  appendTimeline,\n  attachTimelineShot,\n  rememberPendingShot,\n} from './timelineMemory'",
        "import {\n  appendTimeline,\n  attachTimelineShot,\n  latestTimelineMessage,\n  rememberPendingShot,\n  timelineIsRich,\n} from './timelineMemory'",
        1,
    )
    if "latestTimelineMessage" not in body.split("from './timelineMemory'")[0]:
        # already has or different formatting — ensure both names imported
        if "latestTimelineMessage," not in body:
            body = body.replace(
                "  attachTimelineShot,\n  rememberPendingShot,",
                "  attachTimelineShot,\n  latestTimelineMessage,\n  rememberPendingShot,\n  timelineIsRich,",
                1,
            )
            changes.append("timeline-imports")
    else:
        changes.append("timeline-imports")

# local model API imports
if "cancelLocalModelDownload()" in body and "cancelLocalModelDownload," not in body:
    body = body.replace(
        "  downloadLocalModel,\n  loadLocalModel,",
        "  downloadLocalModel,\n  cancelLocalModelDownload,\n  deleteLocalModel,\n  loadLocalModel,",
        1,
    )
    changes.append("local-imports")

# streamTraceOpen state
if "const [streamTraceOpen, setStreamTraceOpen]" not in body:
    if "const [streamTimeline, setStreamTimeline] = useState([])" in body:
        body = body.replace(
            "const [streamTimeline, setStreamTimeline] = useState([])",
            "const [streamTimeline, setStreamTimeline] = useState([])\n  const [streamTraceOpen, setStreamTraceOpen] = useState(false)",
            1,
        )
        changes.append("stream-trace-state")

HANDLERS = """
  const closeCodingTab = useCallback(
    (path) => {
      const target = normalizeRelPath(path)
      const tab = openTabs.find((t) => t.relPath === target)
      if (tab?.dirty) {
        const ok = window.confirm(`Discard unsaved changes to ${tab.title || target}?`)
        if (!ok) return
      }
      const r = closeTab(openTabs, activePath, target)
      setOpenTabs(r.tabs)
      setActivePath(r.activePath)
    },
    [openTabs, activePath],
  )

  const onCodingDraftChange = useCallback((path, draft) => {
    setOpenTabs((tabs) => upsertTabContent(tabs, path, draft))
  }, [])

  const onCodingSave = useCallback(
    async (path, text) => {
      const r = await saveProjectFile(path, text)
      if (r?.ok) setOpenTabs((tabs) => markSaved(tabs, path, text))
      return r
    },
    [saveProjectFile],
  )

  const updatePendingFileContent = useCallback((path, content) => {
    const norm = normalizeRelPath(path)
    setPendingWorkspaceEdits((session) => {
      if (!session?.files?.length) return session
      if (content == null) {
        const files = session.files.filter((f) => normalizeRelPath(f.path) !== norm)
        return files.length ? { ...session, files } : null
      }
      return {
        ...session,
        files: session.files.map((f) =>
          normalizeRelPath(f.path) === norm ? { ...f, content } : f,
        ),
      }
    })
  }, [])

  const onAcceptHunkApplied = useCallback(
    (path, nextDraft, proposedFull) => {
      setOpenTabs((tabs) => upsertTabContent(tabs, path, nextDraft))
      if (nextDraft === proposedFull) {
        setWorkspaceReviewHiddenPaths((s) => new Set(s).add(normalizeRelPath(path)))
        updatePendingFileContent(path, null)
      }
    },
    [updatePendingFileContent],
  )

  const onRejectHunkApplied = useCallback(
    (path, draft, nextProposed) => {
      if (nextProposed == null || nextProposed === draft) {
        setWorkspaceReviewHiddenPaths((s) => new Set(s).add(normalizeRelPath(path)))
        updatePendingFileContent(path, null)
        return
      }
      updatePendingFileContent(path, nextProposed)
    },
    [updatePendingFileContent],
  )

  const onAcceptFileApplied = useCallback(
    async (path, content) => {
      setOpenTabs((tabs) => upsertTabContent(tabs, path, content))
      const r = await saveProjectFile(path, content)
      if (r?.ok) {
        setOpenTabs((tabs) => markSaved(tabs, path, content))
        setWorkspaceReviewHiddenPaths((s) => new Set(s).add(normalizeRelPath(path)))
        updatePendingFileContent(path, null)
      }
      return r
    },
    [saveProjectFile, updatePendingFileContent],
  )

  const onRejectFileApplied = useCallback(
    (path) => {
      setWorkspaceReviewHiddenPaths((s) => new Set(s).add(normalizeRelPath(path)))
      updatePendingFileContent(path, null)
    },
    [updatePendingFileContent],
  )

"""

HOST = """            <div className="coding-workbench">
              <CodingIdeHost
                tabs={openTabs}
                activePath={activePath}
                onSelect={setActivePath}
                onClose={closeCodingTab}
                onSave={onCodingSave}
                onRun={runOpenWorkspaceFile}
                onDraftChange={onCodingDraftChange}
                colorScheme={colorScheme}
                pendingSession={visibleWorkspaceEditsSession}
                workspaceLabel={workspaceDisplayLabel() || ''}
                resolveBaseContent={resolveWorkspaceFileBase}
                onWriteFile={onAcceptFileApplied}
                onDismissReview={() => {
                  setPendingWorkspaceEdits(null)
                  setWorkspaceReviewHiddenPaths(new Set())
                }}
                onOpenFile={openProjectFile}
                activeFileIndex={workspaceReviewFileIndex}
                onActiveFileIndexChange={setWorkspaceReviewFileIndex}
                onFileRemovedFromQueue={(p) =>
                  setWorkspaceReviewHiddenPaths((s) => new Set(s).add(p))
                }
                hideInlineDiffs={hideInlineDiffs}
                onAcceptHunkApplied={onAcceptHunkApplied}
                onRejectHunkApplied={onRejectHunkApplied}
                onAcceptFileApplied={onAcceptFileApplied}
                onRejectFileApplied={onRejectFileApplied}
              />
            </div>
"""

GHOST_ROW = """                    <div className="settings-row">
                      <div className="settings-row__text">
                        <span className="settings-row__label">Ghost completions</span>
                        <p className="settings-row__desc">
                          Suggest code as you type in the Coding editor. Tab accepts, Esc dismisses. Desktop only.
                        </p>
                      </div>
                      <div className="settings-row__control">
                        <GhostCompleteToggle />
                      </div>
                    </div>
"""

if "const closeCodingTab = useCallback" not in body:
    marker = (
        "  useEffect(() => {\n"
        "    const params = new URLSearchParams(window.location.search)\n"
        "    const connected = params.get('google_connected')"
    )
    if marker not in body:
        raise SystemExit("handler marker missing")
    body = body.replace(marker, HANDLERS + marker, 1)
    changes.append("handlers")

start = body.find('<div className="coding-workbench">')
end_marker = (
    '            <div\n'
    '              role="separator"\n'
    '              aria-orientation="vertical"\n'
    '              aria-label="Resize chat panel"'
)
end = body.find(end_marker, start)
if start < 0 or end < 0:
    raise SystemExit(f"workbench markers missing {start} {end}")
if "<CodingIdeHost" not in body[start:end]:
    body = body[:start] + HOST + body[end:]
    changes.append("workbench")

if "activePath={filePreview?.relPath || ''}" in body:
    body = body.replace("activePath={filePreview?.relPath || ''}", "activePath={activePath || ''}", 1)
    changes.append("tree")

old_edits = (
    "        if (streamResult?.file_edits?.length) {\n"
    "          setPendingWorkspaceEdits({ id: Date.now(), files: streamResult.file_edits })\n"
    "        }"
)
if "for (const f of edits)" not in body and old_edits in body:
    body = body.replace(
        old_edits,
        "        if (streamResult?.file_edits?.length) {\n"
        "          setPendingWorkspaceEdits({ id: Date.now(), files: streamResult.file_edits })\n"
        "          setWorkspaceReviewHiddenPaths(new Set())\n"
        "          const edits = streamResult.file_edits\n"
        "          setOpenTabs((tabs) => {\n"
        "            let next = tabs\n"
        "            for (const f of edits) {\n"
        "              const rel = normalizeRelPath(f?.path)\n"
        "              if (!rel) continue\n"
        "              const bodyText = typeof f.content === 'string' ? f.content : ''\n"
        "              next = upsertTab(next, {\n"
        "                relPath: rel,\n"
        "                body: bodyText,\n"
        "                draft: bodyText,\n"
        "                kind: 'text',\n"
        "                loading: false,\n"
        "                error: null,\n"
        "              })\n"
        "            }\n"
        "            return next\n"
        "          })\n"
        "          const first = normalizeRelPath(edits[0]?.path)\n"
        "          if (first) setActivePath(first)\n"
        "        }",
        1,
    )
    changes.append("file-edits")

if "Ghost completions" not in body:
    idx = body.find('id="settings-coding"')
    sec = body.find("</section>", idx)
    if idx >= 0 and sec > idx:
        body = body[:sec] + GHOST_ROW + body[sec:]
        changes.append("ghost")

old_vis = "    const files = pendingWorkspaceEdits.files.filter((f) => !workspaceReviewHiddenPaths.has(f.path))"
if old_vis in body:
    body = body.replace(
        old_vis,
        "    const files = pendingWorkspaceEdits.files.filter((f) => {\n"
        "      const p = normalizeRelPath(f.path)\n"
        "      return !workspaceReviewHiddenPaths.has(f.path) && !workspaceReviewHiddenPaths.has(p)\n"
        "    })",
        1,
    )
    changes.append("hidden-filter")

old_sel = "      setWorkspaceReviewFileIndex(i)\n      requestAnimationFrame(() => {"
if "setActivePath(normalizeRelPath(path))" not in body and old_sel in body:
    body = body.replace(
        old_sel,
        "      setWorkspaceReviewFileIndex(i)\n"
        "      setActivePath(normalizeRelPath(path))\n"
        "      requestAnimationFrame(() => {",
        1,
    )
    changes.append("select-path")

# ensure coding imports present
need = [
    ("CodingIdeHost", "import { CodingIdeHost } from './CodingIdeHost'\n"),
    ("GhostCompleteToggle", "import GhostCompleteToggle from './GhostCompleteToggle'\n"),
]
for needle, stmt in need:
    if needle in body and f"from './{needle}" not in body and f'from "./{needle}' not in body:
        # check proper import form
        pass
if "from './CodingIdeHost'" not in body and 'from "./CodingIdeHost"' not in body:
    body = body.replace(
        "import { CodingEditSummaryCards } from './CodingEditSummaryCards'\n",
        "import { CodingEditSummaryCards } from './CodingEditSummaryCards'\n"
        "import { CodingIdeHost } from './CodingIdeHost'\n",
        1,
    )
    changes.append("import-host")
if "GhostCompleteToggle" not in body.split("from './GhostCompleteToggle'")[0] if "from './GhostCompleteToggle'" in body else True:
    if "from './GhostCompleteToggle'" not in body:
        body = body.replace(
            "import { WorkspaceFileReview } from './WorkspaceFileReview'\n",
            "import { WorkspaceFileReview } from './WorkspaceFileReview'\n"
            "import GhostCompleteToggle from './GhostCompleteToggle'\n",
            1,
        )
        changes.append("import-ghost")

# codingEditorState helpers
for name in ("closeTab", "upsertTabContent", "markSaved", "upsertTab", "normalizeRelPath", "tabFromPreview"):
    if f"{name}" not in body:
        raise SystemExit(f"missing {name} — codingEditorState import broken")

p.write_text(body, encoding="utf-8", newline="\n")
# immediate verify from disk
v = Path(p).read_text(encoding="utf-8")
checks = {
    "CodingIdeHost": "<CodingIdeHost" in v,
    "closeCodingTab": "closeCodingTab" in v,
    "Ghost completions": "Ghost completions" in v,
    "streamTraceOpen state": "const [streamTraceOpen, setStreamTraceOpen]" in v,
    "timelineIsRich import": "timelineIsRich" in v.split("from './timelineMemory'")[0],
    "cancel import": "cancelLocalModelDownload," in v,
}
print("WROTE", changes)
print("CHECKS", checks)
if not all(checks.values()):
    raise SystemExit("verification failed")
print("OK")
