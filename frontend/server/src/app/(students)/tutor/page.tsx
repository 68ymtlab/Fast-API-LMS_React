"use client";

// AI チューター（線形代数 RAG チュータ）単体ページ。
// ChatGPT / Claude と同じ構成: 会話一覧は LMS の左メニュー（AIチューターの下）、中央に会話、下に入力欄。
// 最初は入力欄を真ん中に置く。本体は TutorChat。
import { MathJaxSetup } from "@/components/shared/MathJax";
import { TutorChat } from "@/components/students/tutor/TutorChat";
import TcAccessTime from "@/components/tc_access_time";

export default function TutorPage() {
	return (
		<MathJaxSetup>
			<TcAccessTime page="tutor" />
			<div className="flex h-[calc(100dvh-3rem)] w-full flex-col bg-background">
				<TutorChat showSidebar className="flex-1" />
			</div>
		</MathJaxSetup>
	);
}
