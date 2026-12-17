export type Block = {
  tag: string;
  text: string;
  box: [number, number, number, number];
};

export type SideBlock = {
  tag: string;
  text: string;
  box: [number, number, number, number] | null;
  visual_file?: string;
};

export type ImageInfo = {
  file: string;
  width: number;
  height: number;
};

export type SolutionEvaluation = {
  block_index: number;
  is_correct: boolean;
  comment: string | null;
  verification_method?: string;
};

export type ProblemEvaluation = {
  question_index: number;
  is_complete: boolean;
  is_correct: boolean;
  comment: string | null;
  // 採点の根拠: rule(計算で確認)など / confidence: confirmed・estimated・rule
  verification_method?: string;
  confidence?: string;
  spec_source?: string;
};

export type NoteUploadResponse = {
  upload_id: string;
  document_id: string;
  markdown: string;
  feedback: string;
  blocks: Block[];
  side_blocks?: SideBlock[];
  solution_evaluations: SolutionEvaluation[];
  problem_evaluations: ProblemEvaluation[];
  unit_tags?: string[];
  error_tags?: string[];
  image?: ImageInfo | null;
};

// 再評価(保存して再評価)の結果
export type ReEvaluateResult = {
  solution_evaluations: SolutionEvaluation[];
  problem_evaluations: ProblemEvaluation[];
  feedback?: string | null;
  unit_tags?: string[];
  error_tags?: string[];
};