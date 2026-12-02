"use client";

//// 表示データ変更

import { Edit, EyeOff, Mail, User, UserCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import TcAccessTime from "@/components/tc_access_time";
import { Button } from "@/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "@/components/ui/card";
import axios from "@/lib/axios";

type UserProfile = {
	username?: string | null;
	display_name?: string | null;
	email?: string | null;
	role?: {
		name?: string | null;
	};
};

function StudentSettingsPage() {
	const router = useRouter();
	const [userProfile, setUserProfile] = useState<UserProfile | null>(null);
	const [loading, setLoading] = useState(true);

	useEffect(() => {
		const fetchUserProfile = async () => {
			try {
				const res = await axios.get("/users/me");
				setUserProfile(res.data);
			} catch (error) {
				console.error("ユーザー情報の取得に失敗しました:", error);
			} finally {
				setLoading(false);
			}
		};

		fetchUserProfile();
	}, []);

	const roleName = userProfile?.role?.name ?? "student";
	const roleLabel =
		roleName === "student"
			? "Student"
			: roleName === "teacher"
				? "Teacher"
				: roleName === "admin"
					? "Admin"
					: roleName;

	return (
		<>
			<TcAccessTime page="student_settings" />
			<main className="min-h-screen bg-slate-100">
				<div className="container mx-auto max-w-4xl px-4 pb-8 pt-4 sm:pt-6 max-sm:px-3 max-sm:pt-3">
					<Card>
						<CardHeader>
							<CardTitle className="text-2xl">ユーザー設定</CardTitle>
							<CardDescription className="max-sm:hidden">
								学生アカウント情報の確認と変更ができます
							</CardDescription>
						</CardHeader>
						<CardContent>
							<div className="space-y-6 max-sm:space-y-4">
								{/* ユーザー基本情報 */}
								<div className="space-y-4">
									<h3 className="text-lg font-semibold border-b pb-2 max-sm:text-sm max-sm:pb-1.5">
										基本情報
									</h3>

									<div className="grid grid-cols-1 md:grid-cols-2 gap-6 max-sm:gap-1.5">
										<div className="flex items-center space-x-3 p-4 bg-gray-50 rounded-lg max-sm:min-h-[52px] max-sm:px-3 max-sm:py-1.5">
											<User className="h-5 w-5 text-gray-500" />
											<div className="max-sm:flex max-sm:min-w-0 max-sm:flex-1 max-sm:items-baseline max-sm:gap-3">
												<h4 className="font-semibold text-sm text-gray-600 max-sm:w-24 max-sm:shrink-0 max-sm:text-xs">
													ユーザー名
												</h4>
												<p className="text-lg max-sm:truncate max-sm:text-sm">
													{loading
														? "読み込み中..."
														: (userProfile?.username ?? "-")}
												</p>
											</div>
										</div>

										<div className="flex items-center space-x-3 p-4 bg-gray-50 rounded-lg max-sm:min-h-[52px] max-sm:px-3 max-sm:py-1.5">
											<Mail className="h-5 w-5 text-gray-500" />
											<div className="max-sm:flex max-sm:min-w-0 max-sm:flex-1 max-sm:items-baseline max-sm:gap-3">
												<h4 className="font-semibold text-sm text-gray-600 max-sm:w-24 max-sm:shrink-0 max-sm:text-xs">
													メールアドレス
												</h4>
												<p className="text-lg max-sm:truncate max-sm:text-sm">
													{loading
														? "読み込み中..."
														: (userProfile?.email ?? "-")}
												</p>
											</div>
										</div>

										<div className="flex items-center space-x-3 p-4 bg-gray-50 rounded-lg max-sm:min-h-[52px] max-sm:px-3 max-sm:py-1.5">
											<UserCheck className="h-5 w-5 text-gray-500" />
											<div className="max-sm:flex max-sm:min-w-0 max-sm:flex-1 max-sm:items-baseline max-sm:gap-3">
												<h4 className="font-semibold text-sm text-gray-600 max-sm:w-24 max-sm:shrink-0 max-sm:text-xs">
													ユーザー種別
												</h4>
												<p className="text-lg max-sm:truncate max-sm:text-sm">
													{roleLabel}
												</p>
											</div>
										</div>

										<div className="flex items-center space-x-3 p-4 bg-gray-50 rounded-lg max-sm:min-h-[52px] max-sm:px-3 max-sm:py-1.5">
											<User className="h-5 w-5 text-gray-500" />
											<div className="max-sm:flex max-sm:min-w-0 max-sm:flex-1 max-sm:items-baseline max-sm:gap-3">
												<h4 className="font-semibold text-sm text-gray-600 max-sm:w-24 max-sm:shrink-0 max-sm:text-xs">
													ニックネーム
												</h4>
												<p className="text-lg max-sm:truncate max-sm:text-sm">
													{loading
														? "読み込み中..."
														: (userProfile?.display_name ??
															userProfile?.username ??
															"-")}
												</p>
											</div>
											<Button
												variant="ghost"
												size="sm"
												className="ml-auto max-sm:h-11 max-sm:w-11"
												aria-label="ニックネームを編集"
											>
												<Edit className="h-4 w-4" />
											</Button>
										</div>
									</div>
								</div>

								{/* セキュリティ設定 */}
								<div className="space-y-4">
									<h3 className="text-lg font-semibold border-b pb-2 max-sm:text-sm max-sm:pb-1.5">
										セキュリティ設定
									</h3>

									<div className="flex flex-wrap items-center justify-between gap-3 p-4 bg-gray-50 rounded-lg max-sm:flex-nowrap max-sm:px-3 max-sm:py-1.5">
										<div className="flex items-center space-x-3">
											<EyeOff className="h-5 w-5 text-gray-500" />
											<div className="max-sm:flex max-sm:min-w-0 max-sm:flex-1 max-sm:items-baseline max-sm:gap-3">
												<h4 className="font-semibold text-sm text-gray-600 max-sm:w-24 max-sm:shrink-0 max-sm:text-xs">
													パスワード
												</h4>
												<p className="text-lg max-sm:truncate max-sm:text-sm">
													●●●●●●●●
												</p>
											</div>
										</div>
										<Button
											variant="outline"
											className="max-sm:h-11"
											onClick={() => router.push("/settings/password")}
										>
											<Edit className="h-4 w-4 mr-2 max-sm:hidden" />
											<span className="max-sm:hidden">パスワード変更</span>
											<span className="sm:hidden">変更</span>
										</Button>
									</div>
								</div>

								{/* アカウント情報（説明だけなのでスマホでは省略） */}
								<div className="space-y-4 max-sm:hidden">
									<h3 className="text-lg font-semibold border-b pb-2 max-sm:text-sm max-sm:pb-1.5">
										アカウント情報
									</h3>

									<div className="p-4 bg-green-50 rounded-lg">
										<div className="flex items-start space-x-3">
											<div className="w-2 h-2 bg-green-500 rounded-full mt-2"></div>
											<div>
												<h4 className="font-semibold text-green-800">
													学生権限
												</h4>
												<p className="text-sm text-green-700 mt-1">
													このアカウントは学生権限を持っています。コースの受講、課題提出、成績の確認など、学生向けの機能を利用できます。
												</p>
											</div>
										</div>
									</div>
								</div>
							</div>
						</CardContent>
					</Card>
				</div>
			</main>
		</>
	);
}

export default StudentSettingsPage;
