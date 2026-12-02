import { BIZ_UDPGothic } from "next/font/google";
import Providers from "../providers/AppProviders";
import "./globals.css";

// 選択式の UD 書体（Google Fonts を自己ホスト）。@font-face を定義するだけで、
// 学習者が「BIZ UDPゴシック」を選んだとき（html[data-font="ud"]）にだけ読み込まれる
const bizUd = BIZ_UDPGothic({
	weight: ["400", "700"],
	display: "swap",
	preload: false,
	variable: "--font-biz-ud",
});

// スマホでキーボードが開いたときに画面の高さを縮め、下部固定の操作バーがキーボードに隠れないようにする（Android Chrome 等）
export const viewport = {
	width: "device-width",
	initialScale: 1,
	interactiveWidget: "resizes-content",
};

export const metadata = {
	title: "学習支援システム",
};

export default function RootLayout({
	children,
}: {
	children: React.ReactNode;
}) {
	return (
		<html lang="ja" className={bizUd.variable} suppressHydrationWarning>
			<body>
				{/* 保存済みの文字サイズ倍率と書体を初回描画前に反映する（TextSizeMenu と対） */}
				<script
					// biome-ignore lint/security/noDangerouslySetInnerHtml: 静的文字列のみ
					dangerouslySetInnerHTML={{
						__html: `try{var s=localStorage.getItem("lms-text-scale");if(s&&s!=="1"){document.documentElement.style.fontSize=parseFloat(s)*100+"%"}if(localStorage.getItem("lms-font")==="ud"){document.documentElement.setAttribute("data-font","ud")}}catch(e){}`,
					}}
				/>
				<Providers>{children}</Providers>
			</body>
		</html>
	);
}
