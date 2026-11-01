/** Markdown shown when the user sends `/help` in chat (local only; not sent to the model). */
export const CHAT_HELP_MANUAL_MARKDOWN = `
# Chat manual

Talk in the box. An empty box shows a waveform: click it to start a spoken conversation. Use headphones so the microphone does not hear the reply. The microphone button only types what you say. It does not send.

New chats open in **Ask**, which answers without changing files. **More**, in the toolbar at the bottom of the box, shows other ways to work. **Settings** is where you add a key, download a model, encrypt chats, and connect Google.

Say \`remember …\` to store a fact for later.

## Everyday

| What you can type | What happens |
| --- | --- |
| \`/help\` | Show this guide. |
| \`/introduce\` | A short questionnaire about how you like to be helped. |
| \`/rename\` | Rename this chat. Leave the name off and Prometheus titles it from your first message. |
| \`/copy\` | Copy the last reply. |
| \`/export\` | Download this chat. |
| \`/recap\` | A short summary of where this chat left off. |
| \`/stop\` | Stop the current reply. |
| \`/schedule\` | Run a message later. You can also write a time in the message, such as “in 30 minutes”. |
| \`/doctor\` | Check whether a key or a model is ready. It never prints secrets. |

## When something is running

**Stop** ends it. **Steer** sends one new instruction. A limit in Settings ends a run that gets too long. Quiet hours hold scheduled routines until the window ends.

## Voice

The waveform needs an xAI key in Settings. Text you type while voice is on is sent into that conversation. Click the live waveform to hang up.

## A project folder

Turn on coding mode in Settings, then open a folder. Prometheus can propose edits, and you choose what to keep. Type \`@\` to mention a file. The terminal appears only in that mode.

## More commands

| Command | What it does |
| --- | --- |
| \`/compact\` | Shorten the visible earlier part of this chat. |
| \`/dream\` | Nightly memory pass — \`/dream now\`, \`on\`, \`off\`, or \`revert\`. |
| \`/ci watch owner/repo\` | Wake this chat when GitHub Actions fails (\`/ci list\`, \`/ci stop\`). |
| \`/search-memory …\` | Look through older chats. |
| \`/undo\` | Put files back from the latest saved checkpoint. |
| \`/rewind\` | Drop the last reply, or keep the first few messages. |
| \`/plan\` | Switch to Plan, which does not change files, mail, or the screen. |
| \`/model\` | Show or switch between OpenAI, xAI, and a model on this computer. |
| \`/notify\` | Ask to be notified when a run finishes. |
| \`/loop\` | Repeat a short check while Prometheus is open. \`/loop stop\` ends it. |
| \`/tasks\` | Show work that is still open. |
`.trim()
