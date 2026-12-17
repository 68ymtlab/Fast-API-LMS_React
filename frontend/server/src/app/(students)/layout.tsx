"use client";

import {
	BarChart2,
	Book,
	ChevronRight,
	FileText,
	History,
	Home,
	ListChecks,
	MessageCircle,
	Pencil,
	Settings,
	ShieldQuestion,
	Users,
} from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { memo, type ReactNode, useEffect, useState } from "react";
import { BreadcrumbBackButton } from "@/components/atoms/layout/BreadcrumbBackButton";
import { StudentHeader } from "@/components/atoms/layout/StudentHeader";
import { AppSidebar } from "@/components/atoms/sidebar/AppSidebar";
import { TutorRecentList } from "@/components/students/tutor/TutorRecentList";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import type { SidebarGroups } from "@/types/sidebarGroups";

const sidebarGroups: SidebarGroups[] = [
	{
		groupLabel: "メインメニュー",
		groupItems: [
			{
				title: "ホーム",
				url: "/home",
				icon: Home,
			},
			{
				title: "AIチューター",
				url: "/tutor",
				icon: MessageCircle,
			},
			{
				title: "ノート解析",
				url: "/note",
				icon: FileText,
			},
		],
	},
	{
		groupLabel: "アカウント",
		groupItems: [
			{
				title: "アカウント設定",
				url: "/settings",
				icon: Settings,
			},
		],
	},
	{
		groupLabel: "サポート",
		groupItems: [
			{
				title: "ヘルプ",
				url: "/help",
				icon: ShieldQuestion,
			},
		],
	},
];

// パンくずリストのロジック（ヘッダー内に表示するためexport）
export const useBreadcrumb = () => {
	const pathname = usePathname();
	const router = useRouter();
	const [courseId, setCourseId] = useState<string | null>(null);
	const [currentLessonId, setCurrentLessonId] = useState<string | null>(null);
	const paths = pathname.split("/").filter(Boolean);

	useEffect(() => {
		if (typeof window === "undefined") return;
		const currentPaths = pathname.split("/").filter(Boolean);

		if (currentPaths[0] === "course" && currentPaths[1]) {
			window.sessionStorage.setItem("currentCourseId", currentPaths[1]);
		}
		if (currentPaths[0] === "lesson" && currentPaths[1] && currentPaths[2]) {
			window.sessionStorage.setItem("currentCourseId", currentPaths[1]);
			window.sessionStorage.setItem("currentLessonId", currentPaths[2]);
		}

		setCourseId(window.sessionStorage.getItem("currentCourseId"));
		setCurrentLessonId(window.sessionStorage.getItem("currentLessonId"));
	}, [pathname]);

	if (pathname === "/home") return null;

	return { paths, courseId, currentLessonId, router };
};

// パンくずリストコンポーネント（ヘッダー内埋め込み用・コンパクト版）
export const StudentBreadcrumbInline = memo(() => {
	const pathname = usePathname();
	const router = useRouter();
	const [courseId, setCourseId] = useState<string | null>(null);
	const [currentLessonId, setCurrentLessonId] = useState<string | null>(null);
	const paths = pathname.split("/").filter(Boolean);

	useEffect(() => {
		if (typeof window === "undefined") return;
		const currentPaths = pathname.split("/").filter(Boolean);

		if (currentPaths[0] === "course" && currentPaths[1]) {
			window.sessionStorage.setItem("currentCourseId", currentPaths[1]);
		}
		if (currentPaths[0] === "lesson" && currentPaths[1] && currentPaths[2]) {
			window.sessionStorage.setItem("currentCourseId", currentPaths[1]);
			window.sessionStorage.setItem("currentLessonId", currentPaths[2]);
		}

		setCourseId(window.sessionStorage.getItem("currentCourseId"));
		setCurrentLessonId(window.sessionStorage.getItem("currentLessonId"));
	}, [pathname]);

	if (pathname === "/home") return null;

	return (
		// スマホ幅では「戻る」と現在のページ名だけを出す（途中の階層は省略）
		<nav
			aria-label="現在地"
			className="flex items-center text-xs text-gray-400 gap-1 min-w-0 overflow-x-auto whitespace-nowrap [&>*]:shrink-0 max-sm:[&>*:not(:first-child):not(:last-child)]:hidden"
		>
			{/* 戻るボタン */}
			<BreadcrumbBackButton onClick={() => router.back()} className="mr-1" />

			{/* ホーム */}
			<button
				type="button"
				onClick={() => router.push("/home")}
				className="flex items-center gap-1 hover:text-gray-600 transition-colors"
			>
				<Home className="size-3.5" />
				<span className="hidden sm:inline">ホーム</span>
			</button>

			{/* /course/[course_id] */}
			{paths[0] === "course" && paths[1] && paths.length === 2 && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<Book className="size-3.5" />
						コース
					</span>
				</>
			)}

			{/* /course/[course_id]/assignments */}
			{paths[0] === "course" && paths[1] && paths[2] === "assignments" && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<button
						type="button"
						onClick={() => router.push(`/course/${paths[1]}`)}
						className="flex items-center gap-1 hover:text-gray-600 transition-colors"
					>
						<Book className="size-3.5" />
						コース
					</button>
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<FileText className="size-3.5" />
						課題提出
					</span>
				</>
			)}

			{/* /lesson/[lesson_id]/[page] */}
			{paths[0] === "lesson" && paths[1] && paths[2] && courseId && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<button
						type="button"
						onClick={() => router.push(`/course/${courseId}`)}
						className="flex items-center gap-1 hover:text-gray-600 transition-colors"
					>
						<Book className="size-3.5" />
						コース
					</button>
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<FileText className="size-3.5" />
						教科書ページ
					</span>
				</>
			)}

			{/* /weekflows/[course_id]/[week_id] */}
			{paths[0] === "weekflows" && paths[1] && paths[2] && !paths[3] && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<button
						type="button"
						onClick={() => router.push(`/course/${paths[1]}`)}
						className="flex items-center gap-1 hover:text-gray-600 transition-colors"
					>
						<Book className="size-3.5" />
						コース
					</button>
					{courseId && currentLessonId && (
						<>
							<ChevronRight className="size-3.5 mx-0.5" />
							<button
								type="button"
								onClick={() =>
									router.push(`/lesson/${courseId}/${currentLessonId}/1`)
								}
								className="flex items-center gap-1 hover:text-gray-600 transition-colors"
							>
								<FileText className="size-3.5" />
								教科書ページ
							</button>
						</>
					)}
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<ListChecks className="size-3.5" />
						演習問題一覧
					</span>
				</>
			)}

			{/* /weekflows/[course_id]/[week_id]/set/[set_id]（演習セット） */}
			{paths[0] === "weekflows" &&
				paths[1] &&
				paths[2] &&
				paths[3] === "set" &&
				paths[4] && (
					<>
						<ChevronRight className="size-3.5 mx-0.5" />
						<button
							type="button"
							onClick={() => router.push(`/course/${paths[1]}`)}
							className="flex items-center gap-1 hover:text-gray-600 transition-colors"
						>
							<Book className="size-3.5" />
							コース
						</button>
						<ChevronRight className="size-3.5 mx-0.5" />
						<button
							type="button"
							onClick={() => router.push(`/weekflows/${paths[1]}/${paths[2]}`)}
							className="flex items-center gap-1 hover:text-gray-600 transition-colors"
						>
							<ListChecks className="size-3.5" />
							演習問題一覧
						</button>
						<ChevronRight className="size-3.5 mx-0.5" />
						<span className="flex items-center gap-1 text-gray-600 font-medium">
							<ListChecks className="size-3.5" />
							演習問題
						</span>
					</>
				)}

			{/* /weekflows/[course_id]/[week_id]/[flow_id]/session */}
			{paths[0] === "weekflows" &&
				paths[1] &&
				paths[2] &&
				paths[3] &&
				paths[4] === "session" && (
					<>
						<ChevronRight className="size-3.5 mx-0.5" />
						<button
							type="button"
							onClick={() => router.push(`/course/${paths[1]}`)}
							className="flex items-center gap-1 hover:text-gray-600 transition-colors"
						>
							<Book className="size-3.5" />
							コース
						</button>
						{courseId && currentLessonId && (
							<>
								<ChevronRight className="size-3.5 mx-0.5" />
								<button
									type="button"
									onClick={() =>
										router.push(`/lesson/${courseId}/${currentLessonId}/1`)
									}
									className="flex items-center gap-1 hover:text-gray-600 transition-colors"
								>
									<FileText className="size-3.5" />
									教科書ページ
								</button>
							</>
						)}
						<ChevronRight className="size-3.5 mx-0.5" />
						<button
							type="button"
							onClick={() => router.push(`/weekflows/${paths[1]}/${paths[2]}`)}
							className="flex items-center gap-1 hover:text-gray-600 transition-colors"
						>
							<ListChecks className="size-3.5" />
							演習問題一覧
						</button>
						<ChevronRight className="size-3.5 mx-0.5" />
						<span className="flex items-center gap-1 text-gray-600 font-medium">
							<Pencil className="size-3.5" />
							演習問題
						</span>
					</>
				)}

			{/* /weekflows/[course_id]/[week_id]/[flow_id]/completion/[session_id] */}
			{paths[0] === "weekflows" &&
				paths[1] &&
				paths[2] &&
				paths[3] &&
				paths[4] === "completion" &&
				paths[5] && (
					<>
						<ChevronRight className="size-3.5 mx-0.5" />
						<button
							type="button"
							onClick={() => router.push(`/course/${paths[1]}`)}
							className="flex items-center gap-1 hover:text-gray-600 transition-colors"
						>
							<Book className="size-3.5" />
							コース
						</button>
						{courseId && currentLessonId && (
							<>
								<ChevronRight className="size-3.5 mx-0.5" />
								<button
									type="button"
									onClick={() =>
										router.push(`/lesson/${courseId}/${currentLessonId}/1`)
									}
									className="flex items-center gap-1 hover:text-gray-600 transition-colors"
								>
									<FileText className="size-3.5" />
									教科書ページ
								</button>
							</>
						)}
						<ChevronRight className="size-3.5 mx-0.5" />
						<button
							type="button"
							onClick={() => router.push(`/weekflows/${paths[1]}/${paths[2]}`)}
							className="flex items-center gap-1 hover:text-gray-600 transition-colors"
						>
							<ListChecks className="size-3.5" />
							演習問題一覧
						</button>
						<ChevronRight className="size-3.5 mx-0.5" />
						<button
							type="button"
							onClick={() =>
								router.push(
									`/weekflows/${paths[1]}/${paths[2]}/${paths[3]}/session`,
								)
							}
							className="flex items-center gap-1 hover:text-gray-600 transition-colors"
						>
							<Pencil className="size-3.5" />
							演習問題
						</button>
						<ChevronRight className="size-3.5 mx-0.5" />
						<span className="flex items-center gap-1 text-gray-600 font-medium">
							<MessageCircle className="size-3.5" />
							フィードバック
						</span>
					</>
				)}

			{/* /coursescore/[course_id] */}
			{paths[0] === "coursescore" && paths[1] && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<button
						type="button"
						onClick={() => router.push(`/course/${paths[1]}`)}
						className="flex items-center gap-1 hover:text-gray-600 transition-colors"
					>
						<Book className="size-3.5" />
						コース
					</button>
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<BarChart2 className="size-3.5" />
						学習状況照会
					</span>
				</>
			)}

			{/* /note（ノート解析） */}
			{paths[0] === "note" && !paths[1] && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<FileText className="size-3.5" />ノート解析
					</span>
				</>
			)}

			{/* /note/history, /note/history/[id], /note/dashboard */}
			{paths[0] === "note" && (paths[1] === "history" || paths[1] === "dashboard") && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<button
						onClick={() => router.push("/note")}
						className="flex items-center gap-1 hover:text-gray-600 transition-colors"
					>
						<FileText className="size-3.5" />ノート解析
					</button>
					<ChevronRight className="size-3.5 mx-0.5" />
					{paths[1] === "history" && !paths[2] && (
						<span className="flex items-center gap-1 text-gray-600 font-medium">
							<History className="size-3.5" />履歴
						</span>
					)}
					{paths[1] === "history" && paths[2] && (
						<>
							<button
								onClick={() => router.push("/note/history")}
								className="flex items-center gap-1 hover:text-gray-600 transition-colors"
							>
								<History className="size-3.5" />履歴
							</button>
							<ChevronRight className="size-3.5 mx-0.5" />
							<span className="flex items-center gap-1 text-gray-600 font-medium">
								<FileText className="size-3.5" />解析結果
							</span>
						</>
					)}
					{paths[1] === "dashboard" && (
						<span className="flex items-center gap-1 text-gray-600 font-medium">
							<BarChart2 className="size-3.5" />ダッシュボード
						</span>
					)}
				</>
			)}

			{/* /profile */}
			{paths[0] === "profile" && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<Users className="size-3.5" />
						プロフィール
					</span>
				</>
			)}

			{/* /settings */}
			{paths[0] === "settings" && (
				<>
					<ChevronRight className="size-3.5 mx-0.5" />
					<span className="flex items-center gap-1 text-gray-600 font-medium">
						<Settings className="size-3.5" />
						設定
					</span>
				</>
			)}
		</nav>
	);
});

const StudentLayoutInner = memo(({ children }: { children: ReactNode }) => {
	return (
		<div className="flex min-h-screen">
			{/* min-h-screen: 長いページでも背景が途中で切れないようにする（以前は h-screen） */}
			<AppSidebar
				sidebarGroups={sidebarGroups}
				renderItemExtra={(item) =>
					item.url === "/tutor" ? <TutorRecentList /> : null
				}
			/>
			<SidebarInset className="bg-gray-100">
				{/* 各ページの min-h-screen にヘッダー分(3rem)が足されて常に少しスクロールしていたのを防ぐ */}
				<main className="flex-1 w-full min-w-0 pt-12 [&_.min-h-screen]:min-h-[calc(100dvh-3rem)]">
					{children}
				</main>
			</SidebarInset>
		</div>
	);
});

const StudentLayout = memo(({ children }: { children: ReactNode }) => {
	return (
		<SidebarProvider defaultOpen={true}>
			<div className="flex flex-col min-h-screen w-full bg-gray-100">
				<StudentHeader />
				<StudentLayoutInner>{children}</StudentLayoutInner>
			</div>
		</SidebarProvider>
	);
});

export default StudentLayout;