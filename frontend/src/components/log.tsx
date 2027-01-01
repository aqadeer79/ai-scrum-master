import { useId } from "react";
import { timeOf } from "@/lib/format";

interface Props {
  count: number;
  open: boolean;
  onToggle: (open: boolean) => void;
  children: React.ReactNode;
}

/** What was said, below something that matters more. It stays folded behind its tab until
 * someone opens it. */
export function Log({ count, open, onToggle, children }: Props) {
  const id = useId();
  return (
    <div className="text-xs text-muted">
      <div className="border-b border-line">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => onToggle(!open)}
          className="-mb-px flex items-center gap-2 rounded-t-md border-b-2 border-transparent px-3 py-2 font-medium hover:bg-sunken hover:text-ink aria-expanded:border-brand aria-expanded:text-ink"
        >
          <svg
            aria-hidden
            viewBox="0 0 16 16"
            className={`size-4 fill-none stroke-current stroke-2 transition-transform ${open ? "rotate-90" : ""}`}
          >
            <path d="M6 3.5 10.5 8 6 12.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          Log ({count})
        </button>
      </div>
      <div id={id} hidden={!open} className="pt-3">
        {count === 0 ? (
          <p>No messages yet.</p>
        ) : (
          <ol aria-label="Log" aria-live="polite" className="space-y-2.5">
            {children}
          </ol>
        )}
      </div>
    </div>
  );
}

/** One line of a log: the time, then what was said. */
export function LogEntry({ sentAt, children }: { sentAt: string; children: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <time dateTime={sentAt} className="w-16 shrink-0">
        {timeOf(sentAt)}
      </time>
      <div className="min-w-0 max-w-prose flex-1 space-y-1 break-words">{children}</div>
    </li>
  );
}
