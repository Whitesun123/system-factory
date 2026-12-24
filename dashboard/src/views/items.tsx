import type { ReactNode } from "react";

export const Title = ({ children, action }: { children: ReactNode; action?: ReactNode }) => <div className="side-title"><h2>{children}</h2>{action}</div>;
export const Nothing = ({ children }: { children: ReactNode }) => <p className="faint small" style={{ padding: "2px 8px" }}>{children}</p>;
export function Item({ icon, current, onClick, meta, title, children }: { icon: ReactNode; current: boolean; onClick: () => void; meta?: string; title?: string; children: ReactNode }) {
  return <button className="item" aria-current={current ? "page" : undefined} title={title} onClick={onClick}>{icon}<span className="clip">{children}</span>{meta && <span className="meta num">{meta}</span>}</button>;
}
