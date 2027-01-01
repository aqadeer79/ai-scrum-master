import type { ComponentProps } from "react";

const STYLES = {
  primary: "action text-on-brand hover:opacity-90",
  secondary: "border border-line bg-surface hover:bg-sunken",
  quiet: "text-muted hover:bg-sunken hover:text-ink",
};

type ButtonProps = ComponentProps<"button"> & { look?: keyof typeof STYLES };

export function Button({ look = "secondary", className = "", ...props }: ButtonProps) {
  return (
    <button
      type="button"
      className={`rounded-full px-4 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${STYLES[look]} ${className}`}
      {...props}
    />
  );
}

const TONES = {
  plain: "bg-sunken text-muted",
  good: "bg-good-soft text-good",
  warn: "bg-warn-soft text-warn",
  bad: "bg-bad-soft text-bad",
};

export type Tone = keyof typeof TONES;

export function Tag({ tone = "plain", children }: { tone?: Tone; children: React.ReactNode }) {
  return (
    <span
      className={`inline-block rounded px-1.5 py-0.5 text-xs font-medium whitespace-nowrap ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

export function Problem({ children }: { children: React.ReactNode }) {
  return (
    <p role="alert" className="rounded-md bg-bad-soft px-3 py-2 text-sm text-bad">
      {children}
    </p>
  );
}

/** Turns while something is under way. The text beside it says what. */
export function Spinner({ large = false }: { large?: boolean }) {
  return (
    <span
      aria-hidden
      className={`inline-block shrink-0 animate-spin rounded-full border-line border-t-brand ${
        large ? "size-14 border-4" : "size-5 border-2"
      }`}
    />
  );
}
