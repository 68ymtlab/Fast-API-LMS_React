"use client";

import Link from "next/link";
import { useEffect } from "react";
import { Button } from "@/components/ui/button";

export default function ErrorPage({
	error,
	reset,
}: {
	error: Error & { digest?: string };
	reset: () => void;
}) {
	useEffect(() => {
		console.error(error);
	}, [error]);

	return (
		<div className="flex flex-col items-center justify-center px-4 py-20 text-center">
			<h1 className="pb-6 text-3xl font-bold sm:text-4xl">
				エラーが発生しました
			</h1>
			<p className="pb-4">
				画面の表示中に問題が起きました。もう一度試すか、ホームに戻ってください。
				<br />
				解決しない場合は、担当の先生に、操作していた画面と時刻を伝えてください。
			</p>

			<div className="mt-6 flex flex-wrap justify-center gap-4">
				<Button variant="default" onClick={() => reset()}>
					もう一度試す
				</Button>
				<Button variant="outline" asChild>
					<Link href="/home">ホームに戻る</Link>
				</Button>
			</div>
		</div>
	);
}
