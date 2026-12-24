// SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors
// SPDX-License-Identifier: Apache-2.0
import { init, decompress } from "@bokuweb/zstd-wasm";

// Each content-addressed file contains the line dictionary for one source
// path and the line order for every report that included it.
async function readVersion(digest, slot) {
  if (!/^[a-f0-9]{64}$/.test(digest))
    throw new Error("Invalid coverage file identity");
  const response = await fetch(`assets/reports/${digest}.json.zst`);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const packed = new Uint8Array(await response.arrayBuffer());
  const actual = Array.from(
    new Uint8Array(await crypto.subtle.digest("SHA-256", packed)),
    (b) => b.toString(16).padStart(2, "0"),
  ).join("");
  if (actual !== digest) throw new Error("Coverage file checksum mismatch");
  const [lines, versions] = JSON.parse(
    new TextDecoder().decode(decompress(packed)),
  );
  const [numbered, indices] = versions[slot];
  const text = indices
    .map((i) => {
      if (!Number.isInteger(i) || typeof lines[i] !== "string")
        throw new Error("Invalid coverage line index");
      return lines[i];
    })
    .join("");
  return { numbered, text };
}

export async function selectReport(archive, slot) {
  if (!Number.isInteger(slot) || slot < 0 || slot >= archive.reports)
    throw new Error("Invalid coverage version");
  const wasm = archive.shared ? "../benchmarks/assets/zstd.wasm" : "zstd.wasm";
  await init(new URL(wasm, import.meta.url).href);
  const cache = new Map();
  const files = new Map();
  for (const [name, [mime, digest, missing]] of Object.entries(archive.files)) {
    if (!missing.includes(slot)) files.set(name, [mime, digest]);
  }
  return {
    files,
    async read(digest) {
      if (!cache.has(digest)) cache.set(digest, readVersion(digest, slot));
      return cache.get(digest);
    },
  };
}
