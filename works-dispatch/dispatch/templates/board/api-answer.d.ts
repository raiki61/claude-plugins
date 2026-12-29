// scripts/js-types.sh が works-dispatch/dispatch/apitypes.py の ApiAnswer から作った。手で直さない（作り直すのは bash scripts/js-types.sh --write）。

/**
 * 問いを閉じる口の答え。reason は通らなかった訳の種類、said はその文。
 */
export interface ApiAnswer {
  reason?: string;
  said?: string | null;
  question?: string;
  already?: boolean;
  closed?: number;
  answer_to?: string | null;
  answer_status?: ("noticed" | "posted") | null;
}
