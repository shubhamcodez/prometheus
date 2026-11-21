/** Which saved logins and plugins can receive a post. */

export function postTargets(channels, accounts) {
  const byId = new Map((channels || []).map((row) => [row.id, row]))
  const targets = []
  for (const account of accounts || []) {
    const channel = byId.get(account.channel)
    if (!channel?.postable) continue
    const who = [channel.name, account.label, account.username].filter(Boolean).join(' · ')
    targets.push({
      id: account.id,
      title: who,
      via: channel.plugin ? `Plugin · ${channel.plugin.name}` : 'Saved login',
    })
  }
  for (const channel of channels || []) {
    if (!channel.postable || !channel.plugin) continue
    if ((accounts || []).some((account) => account.channel === channel.id)) continue
    targets.push({
      id: `plugin:${channel.id}`,
      title: channel.name,
      via: `Plugin · ${channel.plugin.name}`,
    })
  }
  return targets
}
