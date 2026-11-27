"use client";

import { ALargeSmall } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuLabel,
	DropdownMenuRadioGroup,
	DropdownMenuRadioItem,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

/**
 * 文字サイズ（表示倍率）と書体の切り替えメニュー。
 *
 * html 要素の font-size を変えることで、rem 基準の文字・余白を一括で
 * 拡大縮小する。設定は端末ごとに localStorage に保存し、初回描画前の
 * 反映は app/layout.tsx のインラインスクリプトが行う。
 * Tailwind のブレークポイントは初期フォントサイズ基準で評価されるため、
 * 倍率を変えてもレスポンシブの切り替え位置は動かない。
 */
export const TEXT_SCALE_STORAGE_KEY = "lms-text-scale";

const OPTIONS = [
	{ value: "0.9", label: "小さめ (90%)" },
	{ value: "1", label: "標準 (100%)" },
	{ value: "1.1", label: "大きめ (110%)" },
	{ value: "1.25", label: "特大 (125%)" },
] as const;

/**
 * 書体の切り替え。読みやすい書体は人によって違い、特定の書体が誰にとっても
 * 読みやすいという研究上の根拠は乏しいため、学習者が選べるようにしている。
 * 既定は従来の書体（OS 標準）。選択は html[data-font] で反映する（globals.css）。
 */
export const FONT_STORAGE_KEY = "lms-font";

const FONT_OPTIONS = [
	{ value: "default", label: "標準（従来の書体）" },
	{ value: "ud", label: "BIZ UDPゴシック（UD書体）" },
] as const;

const applyFont = (font: string) => {
	if (font === "ud") {
		document.documentElement.setAttribute("data-font", "ud");
	} else {
		document.documentElement.removeAttribute("data-font");
	}
};

const applyTextScale = (scale: string) => {
	document.documentElement.style.fontSize =
		scale === "1" ? "" : `${Number.parseFloat(scale) * 100}%`;
};

export const TextSizeMenu = () => {
	const [scale, setScale] = useState("1");
	const [font, setFont] = useState("default");

	useEffect(() => {
		try {
			const saved = window.localStorage.getItem(TEXT_SCALE_STORAGE_KEY);
			if (saved && OPTIONS.some((option) => option.value === saved)) {
				setScale(saved);
			}
			const savedFont = window.localStorage.getItem(FONT_STORAGE_KEY);
			if (
				savedFont &&
				FONT_OPTIONS.some((option) => option.value === savedFont)
			) {
				setFont(savedFont);
			}
		} catch {
			// プライベートブラウズ等で localStorage が使えない場合は標準のまま
		}
	}, []);

	const handleChange = (value: string) => {
		setScale(value);
		applyTextScale(value);
		try {
			window.localStorage.setItem(TEXT_SCALE_STORAGE_KEY, value);
		} catch {
			// 保存できなくてもこのタブ内では反映される
		}
	};

	const handleFontChange = (value: string) => {
		setFont(value);
		applyFont(value);
		try {
			window.localStorage.setItem(FONT_STORAGE_KEY, value);
		} catch {
			// 保存できなくてもこのタブ内では反映される
		}
	};

	return (
		<DropdownMenu>
			<DropdownMenuTrigger asChild>
				<Button
					variant="ghost"
					size="icon"
					className="text-gray-500 hover:bg-gray-200/70 h-11 w-11 md:h-7 md:w-7"
					aria-label="文字サイズと書体の変更"
				>
					<ALargeSmall className="size-4" />
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align="end" sideOffset={8}>
				<DropdownMenuLabel>文字サイズ</DropdownMenuLabel>
				<DropdownMenuRadioGroup value={scale} onValueChange={handleChange}>
					{OPTIONS.map((option) => (
						<DropdownMenuRadioItem key={option.value} value={option.value}>
							{option.label}
						</DropdownMenuRadioItem>
					))}
				</DropdownMenuRadioGroup>
				<DropdownMenuSeparator />
				<DropdownMenuLabel>書体</DropdownMenuLabel>
				<DropdownMenuRadioGroup value={font} onValueChange={handleFontChange}>
					{FONT_OPTIONS.map((option) => (
						<DropdownMenuRadioItem key={option.value} value={option.value}>
							{option.label}
						</DropdownMenuRadioItem>
					))}
				</DropdownMenuRadioGroup>
			</DropdownMenuContent>
		</DropdownMenu>
	);
};
