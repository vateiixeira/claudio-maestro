import type { ConversationItem, WaitEndedCard } from '../types/conversation'

// Which cards of a chat belong to the same wait: the line of the wait that was made and the card that says it ended.

/** The card `wait-ended` of an automation in the chat, when there is one. */
export function waitEndedCard(items: ConversationItem[], automationId: string): WaitEndedCard | null {
  for (const item of items) {
    const card = item.type === 'notice' && item.presentation === 'wait-ended' ? item.automation_card : null
    if (card?.presentation === 'wait-ended' && card.automation.id === automationId) return card
  }
  return null
}

/** Whether the chat has the line of the wait that was made (`automation-saved` of a wait) for this automation. */
export function hasWaitRow(items: ConversationItem[], automationId: string): boolean {
  return items.some((item) => {
    const card = item.type === 'notice' && item.presentation === 'automation-saved' ? item.automation_card : null
    return card?.presentation === 'automation-saved' && card.automation.id === automationId && card.automation.once != null
  })
}

/** The card `wait-ended` only updates the line of its wait: it has nothing of its own to show while that line is in the chat. */
export function waitEndedIsCovered(items: ConversationItem[], card: WaitEndedCard): boolean {
  return hasWaitRow(items, card.automation.id)
}

/** An automation that starts on events (not only on a deadline). */
export const hasEvents = (on: unknown[] | null | undefined): boolean => (on?.length ?? 0) > 0
