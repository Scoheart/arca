export const secretHeader: RegExp;
export const blockedHeader: RegExp;
export const bedrockStreamType: string;
export function bedrockRegion(hostname: string): string | undefined;
export const relayRequest: {
  path: string;
  header: string;
  keyChangedHeader: string;
  contentType: string;
  algorithm: string;
  encryption: string;
  type: string;
  lifetimeSeconds: number;
  maxBodyBytes: number;
  maxHeaderBytes: number;
};
export function canRelay(url: URL, method: "GET" | "POST"): boolean;
