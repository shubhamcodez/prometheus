/**
 * /introduce wizard phase over INTRODUCE_STEPS.
 */

import { INTRODUCE_STEP_COUNT } from './userProfileIntroduce'

export const IntroducePhase = Object.freeze({
  OFF: 'off',
  ASKING: 'asking',
  COMPLETE: 'complete',
})

export function classifyIntroduce(wizard) {
  if (!wizard || typeof wizard.stepIndex !== 'number') return IntroducePhase.OFF
  if (wizard.stepIndex >= INTRODUCE_STEP_COUNT) return IntroducePhase.COMPLETE
  return IntroducePhase.ASKING
}

export function introduceStepIndex(wizard) {
  if (!wizard || typeof wizard.stepIndex !== 'number') return -1
  return wizard.stepIndex
}
