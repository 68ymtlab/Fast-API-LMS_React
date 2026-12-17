import type { KeyboardEvent } from "react";
import { useCallback, useRef, useState } from "react";

export const ANSWER_SUBMIT_ERROR_MESSAGE =
	"解答を送信できませんでした。入力内容はそのまま残っています。通信環境を確認して、もう一度「解答する」を押してください。";

/**
 * 日本語入力の変換確定 Enter かどうか。
 * Safari は compositionend の後に isComposing=false の keydown(keyCode 229) を送るため両方を見る。
 */
export const isImeComposing = (e: KeyboardEvent) =>
	e.nativeEvent.isComposing || e.keyCode === 229;

/**
 * 解答送信の共通処理: 二重送信の防止、送信中表示、失敗時のエラー表示。
 */
export function useAnswerSubmission() {
	const [isSubmitting, setIsSubmitting] = useState(false);
	const [submitError, setSubmitError] = useState<string | null>(null);
	const inFlight = useRef(false);

	const submit = useCallback(async (send: () => Promise<void>) => {
		if (inFlight.current) return;
		inFlight.current = true;
		setIsSubmitting(true);
		setSubmitError(null);
		try {
			await send();
		} catch (error) {
			console.error("Error registering answer:", error);
			setSubmitError(ANSWER_SUBMIT_ERROR_MESSAGE);
		} finally {
			inFlight.current = false;
			setIsSubmitting(false);
		}
	}, []);

	return { isSubmitting, submitError, submit };
}
