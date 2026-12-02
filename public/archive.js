"use strict";

(() => {
  const encoder = new TextEncoder();
  const crcTable = new Uint32Array(256);
  for (let n = 0; n < crcTable.length; n++) {
    let value = n;
    for (let bit = 0; bit < 8; bit++) value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
    crcTable[n] = value >>> 0;
  }

  function crc32(bytes) {
    let value = 0xffffffff;
    for (const byte of bytes) value = crcTable[(value ^ byte) & 0xff] ^ (value >>> 8);
    return (value ^ 0xffffffff) >>> 0;
  }

  async function compress(bytes) {
    const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream("deflate-raw"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }

  async function createZip(entries) {
    if (!Array.isArray(entries) || entries.length === 0 || entries.length > 0xffff) throw new Error("壓縮檔沒有圖片或圖片數量超出支援範圍。");
    const names = new Set(), chunks = [], directory = [];
    let offset = 0;
    for (const entry of entries) {
      if (!entry || typeof entry.name !== "string" || !entry.name || entry.name.startsWith("/") ||
          entry.name.includes("\\") || entry.name.split("/").some(part => !part || part === "." || part === "..")) {
        throw new Error("壓縮檔包含無效的圖片路徑。");
      }
      const name = encoder.encode(entry.name);
      if (name.length > 0xffff || names.has(entry.name)) throw new Error("壓縮檔包含重複或過長的圖片名稱。");
      names.add(entry.name);
      const bytes = new Uint8Array(entry.data);
      const compressed = await compress(bytes);
      if (bytes.length > 0xffffffff || compressed.length > 0xffffffff || offset + 30 + name.length + compressed.length > 0xffffffff) {
        throw new Error("圖片總大小超出 ZIP 格式支援範圍。");
      }
      const checksum = crc32(bytes);
      const header = new Uint8Array(30 + name.length);
      const view = new DataView(header.buffer);
      view.setUint32(0, 0x04034b50, true);
      view.setUint16(4, 20, true);
      view.setUint16(6, 0x0800, true);
      view.setUint16(8, 8, true);
      view.setUint16(12, 0x0021, true);
      view.setUint32(14, checksum, true);
      view.setUint32(18, compressed.length, true);
      view.setUint32(22, bytes.length, true);
      view.setUint16(26, name.length, true);
      header.set(name, 30);
      chunks.push(header, compressed);
      directory.push({ name, checksum, compressedSize: compressed.length, size: bytes.length, offset });
      offset += header.length + compressed.length;
    }

    const directoryOffset = offset;
    for (const entry of directory) {
      const header = new Uint8Array(46 + entry.name.length);
      const view = new DataView(header.buffer);
      view.setUint32(0, 0x02014b50, true);
      view.setUint16(4, 20, true);
      view.setUint16(6, 20, true);
      view.setUint16(8, 0x0800, true);
      view.setUint16(10, 8, true);
      view.setUint16(14, 0x0021, true);
      view.setUint32(16, entry.checksum, true);
      view.setUint32(20, entry.compressedSize, true);
      view.setUint32(24, entry.size, true);
      view.setUint16(28, entry.name.length, true);
      view.setUint32(42, entry.offset, true);
      header.set(entry.name, 46);
      chunks.push(header);
      offset += header.length;
    }
    if (offset > 0xffffffff) throw new Error("圖片總大小超出 ZIP 格式支援範圍。");
    const end = new Uint8Array(22);
    const endView = new DataView(end.buffer);
    endView.setUint32(0, 0x06054b50, true);
    endView.setUint16(8, directory.length, true);
    endView.setUint16(10, directory.length, true);
    endView.setUint32(12, offset - directoryOffset, true);
    endView.setUint32(16, directoryOffset, true);
    chunks.push(end);
    return new Blob(chunks, { type: "application/zip" });
  }

  window.SunnyEggArchive = { createZip };
})();
