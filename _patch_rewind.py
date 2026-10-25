from pathlib import Path

path = Path(r"D:\JARVIS\frontend\src\App.jsx")
text = path.read_text(encoding="utf-8")
old = (
    "                    {isLatest ? (\n"
    "                      <button\n"
    '                        type="button"\n'
    '                        className="msg-action"\n'
    '                        title="Rewind: drop this reply"\n'
    '                        aria-label="Rewind: drop this reply"\n'
    "                        onClick={async () => {\n"
    "                          if (!currentChatId) return\n"
    "                          if (!confirm('Drop the last assistant reply from this chat?')) return\n"
    "                          try {\n"
    "                            await rewindChat(currentChatId)\n"
    "                            await selectChat(currentChatId)\n"
    "                            await refreshChatList()\n"
    "                          } catch (e) {\n"
    "                            setAppNotice(e?.message || 'Rewind failed.')\n"
    "                          }\n"
    "                        }}\n"
    "                      >\n"
    '                        <ChatGlyph name="rewind" />\n'
    "                      </button>\n"
    "                    ) : null}"
)
new = (
    "                    {isLatest ? (\n"
    "                      <button\n"
    '                        type="button"\n'
    '                        className="msg-action"\n'
    '                        title="Rewind: drop this reply and restore your prompt"\n'
    '                        aria-label="Rewind: drop this reply and restore your prompt"\n'
    "                        onClick={async () => {\n"
    "                          if (!currentChatId) return\n"
    "                          try {\n"
    "                            const result = await rewindChat(currentChatId, null, true)\n"
    "                            const prompt = typeof result?.prompt === 'string' ? result.prompt : ''\n"
    "                            if (prompt) {\n"
    "                              setInput(prompt)\n"
    "                              requestAnimationFrame(() => {\n"
    "                                const el = chatInputRef.current\n"
    "                                if (!el) return\n"
    "                                el.focus()\n"
    "                                el.setSelectionRange(prompt.length, prompt.length)\n"
    "                              })\n"
    "                            }\n"
    "                            await selectChat(currentChatId)\n"
    "                            await refreshChatList()\n"
    "                            setAppNotice(\n"
    "                              prompt\n"
    "                                ? 'Rewound — your message is back in the composer.'\n"
    "                                : 'Dropped the last reply.',\n"
    "                            )\n"
    "                          } catch (e) {\n"
    "                            setAppNotice(e?.message || 'Rewind failed.')\n"
    "                          }\n"
    "                        }}\n"
    "                      >\n"
    '                        <ChatGlyph name="rewind" />\n'
    "                      </button>\n"
    "                    ) : null}"
)
if old not in text:
    raise SystemExit("OLD BLOCK NOT FOUND")
path.write_text(text.replace(old, new, 1), encoding="utf-8")
print("patched ok")
