// scripts/js-types.sh が works-dispatch/dispatch/apitypes.py の ApiAnswer から作った。手で直さない（作り直すのは bash scripts/js-types.sh --write）。

/**
 * 書く口（タスク・足し・問い・取り）の答え。reason は通らなかった訳の種類、said はその文。
 */
export interface ApiAnswer {
  id?: string;
  state?: string | null;
  held?: string;
  reason?: string;
  said?: string | null;
  retry_after?: number;
  task?: string;
  lease?: Lease | null;
  question?: string;
  already?: boolean;
  closed?: number;
  answer_to?: string | null;
  answer_status?: ("noticed" | "posted") | null;
}
/**
 * タスクの取り手と期限（taskcore/claim）。
 */
export interface Lease {
  claimant: string;
  lease_expires_at: number;
  ttl_seconds: unknown;
  fence: number;
}
