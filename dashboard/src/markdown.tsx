import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";
import { CodeBlock } from "./components";

const plain = (node: ReactNode): string =>
  typeof node === "string" ? node : Array.isArray(node) ? node.map(plain).join("")
    : node && typeof node === "object" && "props" in node ? plain((node.props as { children?: ReactNode }).children) : "";

/** Raw HTML stays text and images are not loaded: a reply cannot reach out of the page. */
export default function MarkdownBody({ text }: { text: string }) {
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[[rehypeHighlight, { detect: false }]]} components={{
        a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
        img: ({ alt }) => <span className="faint">[image{alt ? `: ${alt}` : ""}]</span>,
        pre: ({ children }) => {
          const props = (children as { props?: { className?: string } } | undefined)?.props;
          return <CodeBlock title={/language-([\w+-]+)/.exec(props?.className ?? "")?.[1] ?? "text"} text={plain(children).replace(/\n$/, "")}>{children}</CodeBlock>;
        } }}>{text}</ReactMarkdown>
    </div>);
}
