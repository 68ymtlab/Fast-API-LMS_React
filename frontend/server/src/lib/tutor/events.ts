// AI チューターの会話一覧（LMS の左メニュー）と TutorChat の連絡に使う window のイベント。
// 一覧は軽く保ちたいので、TutorChat 本体（MathJax などを読み込む）とは別のファイルに置く

/** 会話一覧の 1 件（/api/tutor/conversations の items） */
export interface TutorConversationItem {
	id: number;
	title: string;
	page_title?: string | null;
	turn_count?: number;
	ended?: boolean;
	last_activity_at?: string | null;
}

export const TUTOR_EVENTS = {
	/** TutorChat → 一覧：会話の一覧と、いま開いている会話（detail: { items, currentId }） */
	conversations: "tutor:conversations",
	/** 一覧 → TutorChat：この会話に切り替える（detail: { id }） */
	switch: "tutor:switch",
	/** 一覧 → TutorChat：新しい会話を始める */
	newConversation: "tutor:new",
} as const;

export type TutorConversationsDetail = {
	items: TutorConversationItem[];
	currentId: number | null;
};
