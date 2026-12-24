/** Four neighbouring ports. Windows reserves ranges that change with a restart; SF_E2E_PORT moves the tests out of one. */
const first = Number(process.env.SF_E2E_PORT ?? 8796);
export const RESTARTED = first, MAIN = first + 1, FAKE_PORT = first + 2, LIVE_PORT = first + 3;
