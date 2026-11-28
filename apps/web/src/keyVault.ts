const encoder = new TextEncoder();
const version = 1;
const saltBytes = 16;
const ivBytes = 12;

const encode = (value: Uint8Array) => btoa(Array.from(value, (byte) => String.fromCharCode(byte)).join(""));
const decode = (value: string) => Uint8Array.from(atob(value), (character) => character.charCodeAt(0));

export const minimumPassphraseLength = 12;
export const encryptedKeyName = (scope: string) => "arca.web.encrypted-key." + scope;

async function encryptionKey(passphrase: string, salt: Uint8Array<ArrayBuffer>) {
  const material = await crypto.subtle.importKey("raw", encoder.encode(passphrase), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", hash: "SHA-256", salt, iterations: 600_000 },
    material,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

function cipher(scope: string, iv: Uint8Array<ArrayBuffer>): AesGcmParams {
  return { name: "AES-GCM", iv, additionalData: encoder.encode(version + ":" + encryptedKeyName(scope)) };
}

export async function sealKey(scope: string, key: string, passphrase: string) {
  const salt = crypto.getRandomValues(new Uint8Array(saltBytes));
  const iv = crypto.getRandomValues(new Uint8Array(ivBytes));
  const encryption = await encryptionKey(passphrase, salt);
  const ciphertext = await crypto.subtle.encrypt(cipher(scope, iv), encryption, encoder.encode(key));
  return JSON.stringify({ version, salt: encode(salt), iv: encode(iv), ciphertext: encode(new Uint8Array(ciphertext)) });
}

export async function openKey(scope: string, record: string, passphrase: string) {
  const saved = JSON.parse(record);
  if (saved?.version !== version || typeof saved.salt !== "string" ||
      typeof saved.iv !== "string" || typeof saved.ciphertext !== "string") {
    throw new Error("Unrecognized encrypted key.");
  }
  const salt = decode(saved.salt);
  const iv = decode(saved.iv);
  if (salt.length !== saltBytes || iv.length !== ivBytes) throw new Error("Invalid encrypted key.");
  const encryption = await encryptionKey(passphrase, salt);
  const plaintext = await crypto.subtle.decrypt(cipher(scope, iv), encryption, decode(saved.ciphertext));
  return new TextDecoder().decode(plaintext);
}
