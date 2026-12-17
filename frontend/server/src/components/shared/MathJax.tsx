"use client";

import { MathJax as BetterMathJax, MathJaxContext } from "better-react-mathjax";
import {
	type FC,
	memo,
	type ReactNode,
	useEffect,
	useMemo,
	useState,
} from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeRaw from "rehype-raw";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import config from "@/lib/utils/config";
import "./style.css";

type Props = {
	children: ReactNode;
};

// 使う拡張は最初に読み込んでおく。必要になったときの読み込み（autoload）に任せると、チューターの回答で
// \boldsymbol が赤い未定義の命令のまま表示された（2026-12-13 の画面の確認）。html も packages に書くだけでは読み込まれない
const mathJaxConfig = {
	// 学生が書いた数式を管理者が開く画面でも使うため、safe 拡張を読み込む。
	// 数式の中の \href{javascript:...}、\class、\style などの危険な使い方を無効にする。
	loader: { load: ["[tex]/html", "[tex]/boldsymbol", "ui/safe"] },
	tex: {
		packages: { "[+]": ["html", "boldsymbol", "ams"] },
		inlineMath: [
			["$", "$"],
			["\\(", "\\)"],
		],
		displayMath: [
			["$$", "$$"],
			["\\[", "\\]"],
		],
	},
};

export const MathJaxSetup: FC<Props> = (props) => {
	const { children } = props;
	return (
		<MathJaxContext
			config={mathJaxConfig}
			version={3}
			src="/libs/MathJax/es5/tex-mml-chtml.js"
		>
			{children}
		</MathJaxContext>
	);
};

type MathJaxProps = {
	text: string;
	// true のとき、数式の中の「\」を Markdown に消されないよう守る。
	// 行列の改行(\\)や \{ が、Markdown の変換で壊れるのを防ぐ。
	// AI が書いた文章(フィードバックなど)で使う。既に「\\\\」と二重に書いてある教材には付けない。
	protectMath?: boolean;
	// true のとき、学生が書いた文章として扱う(ノートの本文・AI が学生の文を引用しうるコメントなど)。
	// HTML をそのまま使わず(rehype-raw なし)、style / className も許さず、画像も表示しない。
	// (画面を覆う偽の表示や、外部の画像で管理者の閲覧を追跡されるのを防ぐ)
	untrusted?: boolean;
};

// 学生の文章用の設定。HTML は使わず、既定の安全な一覧(style / className なし)で消毒する
const untrustedRehypePlugins = [[rehypeSanitize, defaultSchema]] as const;
const untrustedDisallowed = ["img"];

// Markdown は「\」+記号を、エスケープとして1文字に変換する(\\ → \)。
// 数式の中の「\」をすべて2つにしておけば、変換後に元の「\」に戻る。
const MATH_SPAN = /\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]/g;
const protectMathBackslashes = (content: string): string =>
	content.replace(MATH_SPAN, (m) => m.replace(/\\/g, "\\\\"));

const customSchema = {
	...defaultSchema,
	attributes: {
		...defaultSchema.attributes,
		"*": [
			...(defaultSchema.attributes?.["*"] || []),
			"className",
			"style",
			"align",
		],
		table: ["width", "height", "border", "cellspacing", "cellpadding"],
		td: ["width", "height", "colspan", "rowspan", "align"],
		th: ["width", "height", "colspan", "rowspan", "align"],
		tr: ["height"],
		img: [...(defaultSchema.attributes?.img || []), "width", "height", "style"],
	},
	clobberPrefix: defaultSchema.clobberPrefix,
};

const filterMathJaxTestContent = (content: string): string => {
	let filteredContent = content;

	filteredContent = filteredContent.replace(
		/#### MathJaxテスト[\s\S]*?(?=####|###|##|#|$)/g,
		"",
	);
	filteredContent = filteredContent.replace(
		/### MathJaxテスト[\s\S]*?(?=####|###|##|#|$)/g,
		"",
	);
	filteredContent = filteredContent.replace(
		/## MathJaxテスト[\s\S]*?(?=####|###|##|#|$)/g,
		"",
	);
	filteredContent = filteredContent.replace(
		/# MathJaxテスト[\s\S]*?(?=####|###|##|#|$)/g,
		"",
	);

	filteredContent = filteredContent.replace(
		/<h4[^>]*>MathJaxテスト<\/h4>[\s\S]*?(?=<h[1-6]|$)/gi,
		"",
	);
	filteredContent = filteredContent.replace(
		/<h3[^>]*>MathJaxテスト<\/h3>[\s\S]*?(?=<h[1-6]|$)/gi,
		"",
	);
	filteredContent = filteredContent.replace(
		/<h2[^>]*>MathJaxテスト<\/h2>[\s\S]*?(?=<h[1-6]|$)/gi,
		"",
	);
	filteredContent = filteredContent.replace(
		/<h1[^>]*>MathJaxテスト<\/h1>[\s\S]*?(?=<h[1-6]|$)/gi,
		"",
	);

	return filteredContent.replace(/\n{3,}/g, "\n\n").trim();
};

const normalizeImageUrls = (content: string): string => {
	let normalized = content;

	if (config.apiBaseUrl) {
		normalized = normalized.replace(
			/!\[([^\]]*)\]\((\/api\/images\/\d+)\)/g,
			(_, alt, src) => `![${alt}](${config.apiBaseUrl}${src})`,
		);
		normalized = normalized.replace(
			/<img([^>]*?)src=["'](\/api\/images\/\d+)["']([^>]*)>/gi,
			(_, before, src, after) =>
				`<img${before}src="${config.apiBaseUrl}${src}"${after}>`,
		);
	}

	normalized = normalized.replace(
		/!\[([^\]]*)\]\((https?:\/\/[^)]+)\)/g,
		(_, alt, src) => {
			const sizeMatch = alt.match(/^(.*)\s*=(\d+)x(\d*)\s*$/);
			if (sizeMatch) {
				const cleanAlt = sizeMatch[1].trim();
				const widthAttr = sizeMatch[2] ? ` width="${sizeMatch[2]}"` : "";
				const heightAttr = sizeMatch[3] ? ` height="${sizeMatch[3]}"` : "";
				const styleAttr =
					sizeMatch[2] || sizeMatch[3]
						? ` style="width:${sizeMatch[2] ? `${sizeMatch[2]}px` : "auto"};height:${sizeMatch[3] ? `${sizeMatch[3]}px` : "auto"};"`
						: "";
				return `<img src="${src}" alt="${cleanAlt}"${widthAttr}${heightAttr}${styleAttr} />`;
			}
			return `<img src="${src}" alt="${alt}" />`;
		},
	);

	normalized = normalized.replace(
		/!\[([^\]]*)\]\((\/api\/images\/\d+)\)/g,
		(_, alt, src) => `<img src="${src}" alt="${alt}" />`,
	);

	return normalized;
};

const markdownComponents: Components = {
	img: ({ src, alt, ...rest }) => {
		const imageSrc = typeof src === "string" ? src : undefined;
		const sizeMatch = alt?.match(/^(.*)\s*=(\d+)x(\d*)\s*$/);
		if (sizeMatch) {
			const cleanAlt = sizeMatch[1].trim();
			const width = sizeMatch[2] ? `${sizeMatch[2]}px` : undefined;
			const height = sizeMatch[3] ? `${sizeMatch[3]}px` : undefined;
			return (
				// eslint-disable-next-line @next/next/no-img-element
				<img
					src={imageSrc}
					alt={cleanAlt}
					width={width}
					height={height}
					style={{ width, height }}
					{...rest}
				/>
			);
		}
		// eslint-disable-next-line @next/next/no-img-element
		return <img src={imageSrc} alt={alt || ""} {...rest} />;
	},
	td: ({ node: _node, ...props }) => {
		const { vAlign: _vAlign, ...safeProps } = props as typeof props & {
			vAlign?: string;
		};
		return <td {...safeProps} />;
	},
	th: ({ node: _node, ...props }) => {
		const { vAlign: _vAlign, ...safeProps } = props as typeof props & {
			vAlign?: string;
		};
		return <th {...safeProps} />;
	},
	tr: ({ node: _node, ...props }) => {
		const { vAlign: _vAlign, ...safeProps } = props as typeof props & {
			vAlign?: string;
		};
		return <tr {...safeProps} />;
	},
};

/** MathJaxGroup 内で使う Markdown 本体（タイプセットは親が担当） */
export const MathJaxContent: FC<MathJaxProps> = memo(function MathJaxContent({
	text,
	untrusted = false,
}) {
	const normalizedText = useMemo(
		() => normalizeImageUrls(filterMathJaxTestContent(text)),
		[text],
	);

	return (
		<ReactMarkdown
			remarkPlugins={[remarkGfm]}
			rehypePlugins={
				untrusted
					? // biome-ignore lint/suspicious/noExplicitAny: rehype のプラグインの型
						(untrustedRehypePlugins as any)
					: [rehypeRaw, [rehypeSanitize, customSchema]]
			}
			components={markdownComponents}
			disallowedElements={untrusted ? untrustedDisallowed : undefined}
			unwrapDisallowed={untrusted}
		>
			{normalizedText}
		</ReactMarkdown>
	);
});

/** 複数ブロックをまとめて 1 回だけタイプセットする */
export const MathJaxGroup: FC<Props> = ({ children }) => (
	<BetterMathJax hideUntilTypeset="first">{children}</BetterMathJax>
);

type DebouncedMathJaxProps = MathJaxProps & {
	delayMs?: number;
};

/** 編集プレビュー向け。入力のたびにタイプセットしない */
export const DebouncedMathJax: FC<DebouncedMathJaxProps> = ({
	text,
	delayMs = 400,
	untrusted = false,
}) => {
	const [debouncedText, setDebouncedText] = useState(text);

	useEffect(() => {
		const timer = window.setTimeout(() => setDebouncedText(text), delayMs);
		return () => window.clearTimeout(timer);
	}, [text, delayMs]);

	return <MathJax text={debouncedText} untrusted={untrusted} />;
};

export const MathJax: FC<MathJaxProps> = (props) => {
	const { text: rawText, protectMath = false, untrusted = false } = props;
	const text = protectMath ? protectMathBackslashes(rawText) : rawText;
	const normalizedText = useMemo(
		() => normalizeImageUrls(filterMathJaxTestContent(text)),
		[text],
	);

	return (
		<BetterMathJax dynamic hideUntilTypeset="first">
			<ReactMarkdown
				remarkPlugins={[remarkGfm]}
				rehypePlugins={
					untrusted
						? // biome-ignore lint/suspicious/noExplicitAny: rehype のプラグインの型
							(untrustedRehypePlugins as any)
						: [rehypeRaw, [rehypeSanitize, customSchema]]
				}
				components={markdownComponents}
				disallowedElements={untrusted ? untrustedDisallowed : undefined}
				unwrapDisallowed={untrusted}
			>
				{normalizedText}
			</ReactMarkdown>
		</BetterMathJax>
	);
};