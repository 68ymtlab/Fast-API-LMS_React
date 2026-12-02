"use client";

// LMS の左メニューの「AIチューター」の下に出す会話一覧（ChatGPT・Claude の左の一覧と同じ役割）。
//   - /tutor を開いているときだけ出す（ほかのページでは「AIチューター」の項目だけで足りる）
//   - 押すと、/tutor の TutorChat にイベントで「この会話に切り替える」「新しい会話」を伝える
//   - 名前の変更・削除は /tutor の見出しの「…」から（一覧は押して開くだけにして、すっきり保つ）
import { Plus } from "lucide-react";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { useSidebar } from "@/components/ui/sidebar";
import axios from "@/lib/axios";
import {
	TUTOR_EVENTS,
	type TutorConversationItem,
	type TutorConversationsDetail,
} from "@/lib/tutor/events";

const SHOW = 5;

export function TutorRecentList() {
	const pathname = usePathname();
	const onTutor = pathname === "/tutor" || pathname.startsWith("/tutor/");
	const { isMobile, setOpenMobile } = useSidebar();
	const [items, setItems] = useState<TutorConversationItem[]>([]);
	const [currentId, setCurrentId] = useState<number | null>(null);
	const [all, setAll] = useState(false);

	useEffect(() => {
		if (!onTutor) return;
		let alive = true;
		axios
			.get<{ current_id: number | null; items: TutorConversationItem[] }>(
				"/tutor/conversations",
			)
			.then((res) => {
				if (!alive) return;
				setItems(res.data.items ?? []);
				setCurrentId(res.data.current_id ?? null);
			})
			.catch(() => {
				/* 一覧は補助情報。取れなくても会話はできる */
			});
		const onUpdate = (e: Event) => {
			const d = (e as CustomEvent<TutorConversationsDetail>).detail;
			if (!d) return;
			setItems(d.items ?? []);
			setCurrentId(d.currentId ?? null);
		};
		window.addEventListener(TUTOR_EVENTS.conversations, onUpdate);
		return () => {
			alive = false;
			window.removeEventListener(TUTOR_EVENTS.conversations, onUpdate);
		};
	}, [onTutor]);

	if (!onTutor) return null;
	const done = () => {
		if (isMobile) setOpenMobile(false);
	};
	const shown = all ? items : items.slice(0, SHOW);
	return (
		<div className="pt-1 pb-2 pl-7 pr-1 text-[13.5px]">
			<button
				type="button"
				onClick={() => {
					window.dispatchEvent(new CustomEvent(TUTOR_EVENTS.newConversation));
					done();
				}}
				className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-white/70"
			>
				<Plus className="h-4 w-4 shrink-0" aria-hidden="true" />
				新しい会話
			</button>
			{items.length ? (
				<>
					<p className="px-2 pt-3 pb-1 text-[11.5px] text-muted-foreground">
						最近
					</p>
					<ul className="space-y-0.5">
						{shown.map((c) => {
							const active = c.id === currentId;
							return (
								<li key={c.id}>
									<button
										type="button"
										title={c.title}
										aria-current={active ? "true" : undefined}
										onClick={() => {
											window.dispatchEvent(
												new CustomEvent(TUTOR_EVENTS.switch, {
													detail: { id: c.id },
												}),
											);
											done();
										}}
										className={`block w-full truncate rounded-md px-2 py-1.5 text-left ${active ? "bg-white font-semibold" : "hover:bg-white/70"}`}
									>
										{c.title}
									</button>
								</li>
							);
						})}
					</ul>
					{items.length > SHOW ? (
						<button
							type="button"
							onClick={() => setAll((v) => !v)}
							className="mt-1 rounded-md px-2 py-1 text-[12.5px] text-muted-foreground hover:bg-white/70"
						>
							{all ? "少なく表示" : `すべての会話を見る（${items.length}）`}
						</button>
					) : null}
				</>
			) : null}
		</div>
	);
}
