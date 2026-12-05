// One way to report a failure the page cannot show inline (PRODUCT.md principle 5: never masked).
import { toast } from 'sonner'
import { ApiError } from '@/api/http'
import i18n from '@/i18n'

/** What to show for a failure the server reported with `code` (an SSE `error`, a problem's code):
 * the localized advice for the codes the learner can act on (`failure.*`), else the server's text. */
export function failureText(code: string | null | undefined, message: string): string {
  return code ? i18n.t(`failure.${code}`, { defaultValue: message }) : message
}

export const errorMessage = (e: unknown): string =>
  e instanceof ApiError ? failureText(e.code, e.message) : e instanceof Error ? e.message : String(e)

export function toastError(e: unknown): void {
  toast.error(i18n.t('app.error', { message: errorMessage(e) }))
}

export const isStatus = (e: unknown, status: number): boolean => e instanceof ApiError && e.status === status
export const isConflict = (e: unknown): boolean => isStatus(e, 409)
