import type { Shape } from "./shape";
import { buildNetwork, type Network } from "./topology";

const scope = self as unknown as { onmessage: (e: MessageEvent<{ shape: Shape; count: number }>) => void; postMessage: (n: Network, t: Transferable[]) => void };
scope.onmessage = ({ data }) => {
  const n = buildNetwork(data.shape, data.count);
  scope.postMessage(n, [n.position, n.normal, n.traits, ...[n.links, n.tracts, n.bridges, n.branches].flatMap((l) => [l.position, l.path, l.group, l.normal, l.ends])].map((a) => a.buffer as ArrayBuffer));
};
