"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import apiClient from "@/lib/api/apiClient";

/**
 * ログイン日数と獲得ポイント。以前はヘッダーに常時表示していたが、
 * 学習の指標として使っていないため成績照会ページにだけ表示する。
 */
export const LearningRecordBadges = () => {
	const [loginDays, setLoginDays] = useState<number | null>(null);
	const [points, setPoints] = useState<number | null>(null);

	useEffect(() => {
		let active = true;
		apiClient
			.get("/progress/logindays")
			.then((res) => {
				if (active && res.status === 200) setLoginDays(Number(res.data));
			})
			.catch((error) =>
				console.error("ログイン日数の取得に失敗しました:", error),
			);
		apiClient
			.get("/progress/points")
			.then((res) => {
				if (active && res.status === 200) setPoints(Number(res.data));
			})
			.catch((error) => console.error("ポイントの取得に失敗しました:", error));
		return () => {
			active = false;
		};
	}, []);

	const badgeClass = "border-slate-300 bg-white text-slate-700 tabular-nums";
	return (
		<>
			{loginDays !== null && (
				<Badge variant="outline" className={badgeClass}>
					ログイン日数 {loginDays}日
				</Badge>
			)}
			{points !== null && (
				<Badge variant="outline" className={badgeClass}>
					獲得ポイント {points}pt
				</Badge>
			)}
		</>
	);
};
