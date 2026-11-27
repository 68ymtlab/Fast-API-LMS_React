"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { isAxiosError } from "axios";
import { AlertCircle, CheckCircle } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import * as z from "zod";
import TcAccessTime from "@/components/tc_access_time";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "@/components/ui/card";
import {
	Form,
	FormControl,
	FormField,
	FormItem,
	FormLabel,
	FormMessage,
} from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import axios from "@/lib/axios";

const formSchema = z
	.object({
		currentPassword: z.string().min(1, "現在のパスワードを入力してください"),
		newPassword: z
			.string()
			.min(4, "新しいパスワードは4文字以上で入力してください")
			.max(50, "新しいパスワードは50文字以内で入力してください"),
		confirmPassword: z.string().min(1, "パスワードの確認を入力してください"),
	})
	.refine((data) => data.newPassword === data.confirmPassword, {
		message: "新しいパスワードと確認用パスワードが一致しません",
		path: ["confirmPassword"],
	})
	.refine((data) => data.currentPassword !== data.newPassword, {
		message: "現在のパスワードと新しいパスワードが同じです",
		path: ["newPassword"],
	});

type FormData = z.infer<typeof formSchema>;

function PasswordUpdatePage() {
	const router = useRouter();
	const [loading, setLoading] = useState(false);
	const [success, setSuccess] = useState(false);
	const [errorMessage, setErrorMessage] = useState("");

	const form = useForm<FormData>({
		resolver: zodResolver(formSchema),
		defaultValues: {
			currentPassword: "",
			newPassword: "",
			confirmPassword: "",
		},
	});

	const onSubmit = async (data: FormData) => {
		setLoading(true);
		setErrorMessage("");
		setSuccess(false);

		try {
			// ログイン中の本人のパスワードを変更する（成功時は 204）
			await axios.put("/users/me/password", {
				current_password: data.currentPassword,
				new_password: data.newPassword,
			});
			setSuccess(true);
			form.reset();
		} catch (error: unknown) {
			console.error("Error updating password:", error);
			const status = isAxiosError(error) ? error.response?.status : undefined;
			if (status === 400) {
				setErrorMessage("現在のパスワードが正しくありません");
			} else if (status === 422) {
				setErrorMessage("新しいパスワードは4〜50文字で入力してください");
			} else {
				setErrorMessage(
					"パスワードを更新できませんでした。通信環境を確認して、もう一度お試しください",
				);
			}
		} finally {
			setLoading(false);
		}
	};

	return (
		<>
			<TcAccessTime page="student_settings_password" />
			<div className="container mx-auto py-8 px-4 max-w-2xl">
				<Card>
					<CardHeader>
						<CardTitle className="text-2xl">パスワードの更新</CardTitle>
						<CardDescription>
							セキュリティのため、定期的にパスワードを変更することをお勧めします
						</CardDescription>
					</CardHeader>
					<CardContent>
						{success && (
							<Alert className="mb-6 border-green-200 bg-green-50">
								<CheckCircle className="h-4 w-4 text-green-600" />
								<AlertDescription className="text-green-800">
									パスワードが正常に更新されました
								</AlertDescription>
							</Alert>
						)}

						{errorMessage && (
							<Alert variant="destructive" className="mb-6">
								<AlertCircle className="h-4 w-4" />
								<AlertDescription>{errorMessage}</AlertDescription>
							</Alert>
						)}

						<Form {...form}>
							<form
								onSubmit={form.handleSubmit(onSubmit)}
								className="space-y-6"
							>
								<FormField
									control={form.control}
									name="currentPassword"
									render={({ field }) => (
										<FormItem>
											<FormLabel>現在のパスワード</FormLabel>
											<FormControl>
												<Input
													type="password"
													placeholder="現在のパスワードを入力"
													{...field}
													disabled={loading}
												/>
											</FormControl>
											<FormMessage />
										</FormItem>
									)}
								/>

								<FormField
									control={form.control}
									name="newPassword"
									render={({ field }) => (
										<FormItem>
											<FormLabel>新しいパスワード</FormLabel>
											<FormControl>
												<Input
													type="password"
													placeholder="新しいパスワードを入力"
													{...field}
													disabled={loading}
												/>
											</FormControl>
											<FormMessage />
										</FormItem>
									)}
								/>

								<FormField
									control={form.control}
									name="confirmPassword"
									render={({ field }) => (
										<FormItem>
											<FormLabel>新しいパスワード（確認）</FormLabel>
											<FormControl>
												<Input
													type="password"
													placeholder="新しいパスワードを再度入力"
													{...field}
													disabled={loading}
												/>
											</FormControl>
											<FormMessage />
										</FormItem>
									)}
								/>

								<div className="flex justify-center">
									<Button
										type="submit"
										disabled={loading}
										className="w-full max-w-xs"
									>
										{loading ? "更新中..." : "パスワードを変更する"}
									</Button>
								</div>
							</form>
						</Form>
					</CardContent>
				</Card>
			</div>
		</>
	);
}

export default PasswordUpdatePage;
