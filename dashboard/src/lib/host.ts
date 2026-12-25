/** The native window around the page, when there is one. The page can ask it for a dialog; it never names a folder. */
interface Host { postMessage(text: string): void; addEventListener(type: "message", heard: (e: { data: unknown }) => void): void; removeEventListener(type: "message", heard: (e: { data: unknown }) => void): void }
const host = () => (window as { chrome?: { webview?: Host } }).chrome?.webview;

export const hasWindow = () => !!host();
export const askToAdd = () => host()?.postMessage("add-project");
export const askToUpdate = (project: string) => host()?.postMessage(`update-project:${project}`);

/** Calls back with the project to select, or "" when one was removed. */
export function onProject(changed: (id: string) => void): () => void {
  const heard = (e: { data: unknown }) => { if (typeof e.data === "string" && e.data.startsWith("project:")) changed(e.data.slice(8)); };
  host()?.addEventListener("message", heard);
  return () => host()?.removeEventListener("message", heard);
}
