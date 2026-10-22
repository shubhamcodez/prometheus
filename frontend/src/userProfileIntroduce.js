/** Default profile shape (must match `backend/memory/user_profile_io.py`). */
export const EMPTY_USER_PROFILE = {
  identity: { name: null, pronouns: null, languages: null },
  demographics: { age_range: null, gender: null, timezone: null, location: null },
  personality: {
    communication: null,
    learning_style: null,
    risk_tolerance: null,
  },
  preferences: {
    tools_stack: null,
    editor_environment: null,
    code_style: null,
    docs_comments: null,
  },
  goals: { current_projects: null, standing_goals: null },
  boundaries: { topics_avoid: null, accessibility_needs: null },
  appendix_notes: [],
}

/** Wizard steps: `key` is nested path except `appendix` steps. */
export const INTRODUCE_STEPS = [
  {
    key: ['identity', 'name'],
    prompt:
      '**How should I address you?**\n\nYour name or what you like to be called. Say **skip** to leave blank.',
  },
  {
    key: ['demographics', 'location'],
    prompt:
      '**Where are you?**\n\nA city or region. The start of a chat uses this for the weather. **skip** if you prefer not to say.',
  },
  {
    key: ['identity', 'pronouns'],
    prompt: '**Pronouns** (optional)\n\ne.g. they/them, she/her, he/him — or **skip**.',
  },
  {
    key: ['identity', 'languages'],
    prompt:
      '**Languages**\n\nWhich languages should I use with you? **skip** if you want me to follow the language you write in.',
  },
  {
    key: ['demographics', 'timezone'],
    prompt:
      '**Timezone or region**\n\nFor example, US East Coast or London. This helps with reminders and times. **skip** if you prefer not to say.',
  },
  {
    key: ['personality', 'communication'],
    prompt:
      '**Communication style**\n\nDo you prefer short answers, deep dives, formal, casual?',
  },
  {
    key: ['personality', 'learning_style'],
    prompt:
      '**How you like explanations**\n\ne.g. step-by-step, analogies, diagrams described in text.',
  },
  {
    key: ['personality', 'risk_tolerance'],
    prompt:
      '**How bold should I be?**\n\nPrefer careful suggestions, or are you fine with bolder ideas?',
  },
  {
    key: ['preferences', 'tools_stack'],
    prompt: '**What do you use most?**\n\nApps, topics, or tools you want me to keep in mind. **skip** if none.',
  },
  {
    key: ['preferences', 'editor_environment'],
    prompt: '**Where do you work?**\n\nFor example a notes app, a browser, or a code editor. **skip** if it does not matter.',
  },
  {
    key: ['preferences', 'code_style'],
    prompt: '**How should written work look?**\n\nShort or detailed, formal or casual, any formatting you care about. **skip** if you have no preference.',
  },
  {
    key: ['preferences', 'docs_comments'],
    prompt: '**How much explanation do you want with changes?**\n\nA brief note, or a fuller explanation. **skip** to leave this open.',
  },
  {
    key: ['goals', 'current_projects'],
    prompt: '**Current projects or domains**\n\nWhat are you building or learning right now?',
  },
  {
    key: ['goals', 'standing_goals'],
    prompt: '**Standing goals**\n\nLonger-term things I should optimize for when helping you.',
  },
  {
    key: ['boundaries', 'topics_avoid'],
    prompt: '**Topics to avoid or handle gently**\n\nSubjects or tones you do not want.',
  },
  {
    key: ['boundaries', 'accessibility_needs'],
    prompt: '**Accessibility or other needs**\n\nAnything that changes how I should format or explain.',
  },
  {
    appendix: true,
    prompt:
      '**Anything else?**\n\nOne free-form note for your profile (tip, context, boundary). **skip** if nothing.',
  },
]

export const INTRODUCE_STEP_COUNT = INTRODUCE_STEPS.length

const SKIP_RE = /^(skip|n\/a|n_a|na|none|no|—|-|–|\.)$/i

export function normalizeProfileAnswer(text) {
  const t = (text ?? '').trim()
  if (!t || SKIP_RE.test(t)) return null
  return t
}

export function setUserProfileField(obj, path, value) {
  if (!path?.length) return
  let o = obj
  for (let i = 0; i < path.length - 1; i++) {
    const k = path[i]
    if (!o[k] || typeof o[k] !== 'object') o[k] = {}
    o = o[k]
  }
  o[path[path.length - 1]] = value
}

/** Profile body the API accepts, with `location` set. Drops keys outside the saved shape. */
export function profileWithLocation(profile, location) {
  const base = structuredClone(EMPTY_USER_PROFILE)
  const src = profile && typeof profile === 'object' ? profile : {}
  for (const section of Object.keys(base)) {
    if (section === 'appendix_notes') continue
    const block = src[section]
    const dest = base[section]
    if (!block || typeof block !== 'object' || Array.isArray(block)) continue
    if (!dest || typeof dest !== 'object') continue
    for (const key of Object.keys(dest)) {
      if (Object.prototype.hasOwnProperty.call(block, key)) dest[key] = block[key]
    }
  }
  if (Array.isArray(src.appendix_notes)) {
    base.appendix_notes = src.appendix_notes.map((n) => String(n)).filter((n) => n.trim())
  }
  const place = String(location || '').trim()
  base.demographics.location = place || null
  return base
}

export function formatIntroduceWelcome(total) {
  return `# Introduce yourself\n\nAnswer each prompt in chat. There are **${total}** steps. Say **skip** anytime to leave a field empty.\n\n---\n\n`
}

export function formatIntroduceQuestion(stepIndex, total) {
  const step = INTRODUCE_STEPS[stepIndex]
  if (!step) return ''
  return `${step.prompt}\n\n*(Question ${stepIndex + 1} of ${total})*`
}
