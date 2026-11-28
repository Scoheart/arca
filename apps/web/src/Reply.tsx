import { isValidElement, useMemo, useState, type ReactNode } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import remarkParse from "remark-parse";
import rehypeKatex from "rehype-katex";
import { unified } from "unified";
import { ChevronRight, Image as ImageIcon, SquareCode } from "lucide-react";
import { CopyButton } from "./RequestDetails";
import { ProviderMark } from "./RequestSettings";
import { providerOf, type Mode, type Turn } from "./settings";

type MarkdownNode = {
  type: string;
  position?: { start: { offset?: number }; end: { offset?: number } };
  children?: MarkdownNode[];
};
const markdown = unified().use(remarkParse).use(remarkGfm);
const literalTypes = new Set(["code", "inlineCode", "html", "link", "image", "definition"]);

export function mathDelimiters(text: string) {
  if (!text.includes("\\(") && !text.includes("\\[")) return text;
  const protectedRanges: [number, number][] = [];
  const visit = (node: MarkdownNode) => {
    const start = node.position?.start.offset;
    const end = node.position?.end.offset;
    if (literalTypes.has(node.type) && start !== undefined && end !== undefined) protectedRanges.push([start, end]);
    else node.children?.forEach(visit);
  };
  visit(markdown.parse(text));
  const math = /(?<!\\)\\\((.+?)(?<!\\)\\\)|(?<!\\)\\\[([\s\S]+?)(?<!\\)\\\]/g;
  let output = "";
  let cursor = 0;
  for (let match = math.exec(text); match; match = math.exec(text)) {
    const end = match.index + match[0].length;
    const block = protectedRanges.find(([lower, upper]) => lower < end && upper > match!.index);
    if (block) {
      math.lastIndex = block[0] <= match.index ? block[1] : match.index + 1;
      continue;
    }
    output += text.slice(cursor, match.index);
    if (match[1] !== undefined) {
      // Keep literal dollars in TeX without changing the delimiters.
      output += "$" + match[1].replace(/(?<!\\)\$/g, "\\$") + "$";
    } else {
      const lineStart = text.lastIndexOf("\n", match.index - 1) + 1;
      const quote = /^[ \t]*(?:>[ \t]?)*/.exec(text.slice(lineStart, match.index))?.[0] ?? "";
      if (quote.includes(">") && text.slice(lineStart, match.index).trim() === quote.trim()) {
        output += "$$\n" + match[2].replace(/^\n/, "").trimEnd() + "\n" + quote + "$$";
      } else {
        output += "\n\n$$\n" + match[2].trim() + "\n$$\n\n";
      }
    }
    cursor = end;
  }
  return output + text.slice(cursor);
}

function DeferredImage({ src, alt }: { src?: string; alt?: string }) {
  const [load, setLoad] = useState(false);
  const [failed, setFailed] = useState(false);
  return <span className="deferred-image">
    {load && !failed ? <img src={src} alt={alt ?? ""} loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} /> :
      failed ? <span>Image unavailable</span> : src &&
      <button type="button" className="button quiet" onClick={() => setLoad(true)}><ImageIcon size={16} /> Load image</button>}
    {alt && <small>{alt}</small>}
  </span>;
}

function CodeBlock({ children }: { children: ReactNode }) {
  const code = isValidElement<{ className?: string; children?: ReactNode }>(children) ? children.props : undefined;
  const language = code?.className?.match(/(?:^|\s)language-([^\s]+)/)?.[1];
  const source = typeof code?.children === "string" ? code.children : "";
  return <figure className="reply-code">
    <figcaption className="reply-code-heading">
      <span>{language || "Code"}</span>
      {source && <CopyButton value={source} name="Copy code" className="button labeled quiet" />}
    </figcaption>
    <pre tabIndex={0}>{children}</pre>
  </figure>;
}

function RichText({ text, id }: { text: string; id: string }) {
  const content = useMemo(() => mathDelimiters(text), [text]);
  return <div className="prose">
    <Markdown remarkPlugins={[remarkGfm, remarkMath]}
      rehypePlugins={[[rehypeKatex, { strict: "ignore", trust: false }]]}
      remarkRehypeOptions={{ clobberPrefix: "reply-" + id + "-" }}
      components={{
        a: ({ href, children }) => <a href={href} target={href?.startsWith("#") ? undefined : "_blank"} rel="noreferrer noopener">{children}</a>,
        img: ({ src, alt }) => <DeferredImage src={src} alt={alt} />,
        pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
        table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
      }}>{content}</Markdown>
  </div>;
}

export function Reply({ turn, mode, retry, inspect }: {
  turn: Turn; mode: Mode; retry?: () => void; inspect?: (trigger: HTMLButtonElement) => void;
}) {
  const usage = turn.usage;
  const tokens = usage?.total ?? (usage && ((usage.input ?? 0) + (usage.output ?? 0)));
  const elapsed = turn.elapsed !== undefined ? turn.elapsed.toFixed(2) + " s" : undefined;
  const meta = [
    elapsed, turn.firstText === undefined ? undefined : "First text " + turn.firstText.toFixed(2) + " s",
    tokens === undefined ? undefined : tokens + " tokens",
  ].filter(Boolean);
  return <article className="turn" aria-label="Model turn">
    <div className="sent-prompt"><span className="sent-prompt-name">{mode === "Request" ? "Prompt" : "You"}</span><p>{turn.prompt}</p></div>
    <div className="response-heading">
      <ProviderMark id={turn.provider} size={24} />
      <span title={providerOf(turn.provider).name}>{turn.model}</span>
    </div>
    {turn.status === "running" && <div className="running-status" role="status"><span className="status-dot active" />{turn.text ? "Streaming" : turn.reasoning ? "Thinking" : "Connecting"}</div>}
    {turn.reasoning && <details className="reasoning">
      <summary><ChevronRight size={15} /> Reasoning</summary>
      <RichText text={turn.reasoning} id={turn.id + "-reason"} />
    </details>}
    {turn.text && <RichText text={turn.text} id={turn.id} />}
    {!turn.text && !turn.reasoning && turn.status === "complete" && <p className="muted">The provider returned no text.</p>}
    {turn.error && <p className="inline-error" role="alert">{turn.error}{retry && <button type="button" className="button quiet" onClick={retry}>Retry</button>}</p>}
    {turn.status !== "running" && <footer className="turn-footer">
      <div className="turn-meta">{turn.status === "stopped" && <span>Stopped</span>}{meta.map((item, index) => <span key={index}>{item}</span>)}</div>
      <div className="turn-actions">
        {inspect && <button className="button quiet" type="button" onClick={(event) => inspect(event.currentTarget)}>
          <SquareCode size={16} /> Provider response
        </button>}
        {turn.text && <CopyButton name="Copy response" value={turn.text} />}
      </div>
    </footer>}
  </article>;
}
