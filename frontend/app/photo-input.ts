// Заголовок: два uint16 (ширина, высота), затем только RGB, без исходного файла.
export const MAX_SIDE = 512;

export function frame(width: number, height: number, rgba: Uint8ClampedArray) {
  if (![width, height].every(n => Number.isInteger(n) && n > 0 && n <= MAX_SIDE) ||
      rgba.length !== 4 * width * height) throw new Error("pixels");
  const buffer = new ArrayBuffer(4 + width * height * 3);
  const header = new DataView(buffer);
  header.setUint16(0, width);
  header.setUint16(2, height);
  const raw = new Uint8Array(buffer);
  for (let i = 0, j = 4; i < rgba.length; i += 4) {
    raw[j++] = rgba[i];
    raw[j++] = rgba[i + 1];
    raw[j++] = rgba[i + 2];
  }
  return buffer;
}

export function checkHeader(type: string, buffer: ArrayBuffer) {
  const view = new DataView(buffer);
  if (type === "image/png" && view.byteLength >= 24 && view.getUint32(0) === 0x89504e47 &&
    view.getUint32(4) === 0x0d0a1a0a && view.getUint32(12) === 0x49484452) {
    return extent(view.getUint32(16), view.getUint32(20));
  }
  if (type === "image/jpeg" && view.byteLength > 4 && view.getUint16(0) === 0xffd8) {
    let i = 2;
    while (i + 9 < view.byteLength && view.getUint8(i++) === 0xff) {
      while (i < view.byteLength && view.getUint8(i) === 0xff) i++;
      const marker = view.getUint8(i++);
      const length = view.getUint16(i);
      if (length < 2 || marker === 0xda || marker === 0xd9) break;
      if ([0xc0, 0xc1, 0xc2].includes(marker) && length >= 8) {
        return extent(view.getUint16(i + 5), view.getUint16(i + 3));
      }
      i += length;
    }
  }
  throw new Error("format");
}

function extent(width: number, height: number) {
  if (!width || !height || width * height > 24000000 || width > 10000 || height > 10000) throw new Error("size");
  const scale = Math.min(1, MAX_SIDE / Math.max(width, height));
  return [Math.max(1, Math.round(width * scale)), Math.max(1, Math.round(height * scale))];
}

export async function prepare(file: File, signal: AbortSignal) {
  if (!file.size || file.size > 10 * 1024 * 1024) throw new Error("size");
  checkHeader(file.type, await file.slice(0, 262144).arrayBuffer());
  signal.throwIfAborted();
  const bitmap = await createImageBitmap(file);
  try {
    signal.throwIfAborted();
    const [w, h] = extent(bitmap.width, bitmap.height);
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("canvas");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, w, h);
    context.drawImage(bitmap, 0, 0, w, h);
    return context.getImageData(0, 0, w, h);
  } finally {
    bitmap.close();
  }
}

export function mergedProducts(existing: string, draft: string) {
  const key = (s: string) => s.trim().toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ");
  const seen = new Set(existing.split(/[,;\n]/).map(key));
  const added: string[] = [];
  for (const piece of draft.split(/[,;\n]/)) {
    const name = key(piece);
    if (!name || seen.has(name)) continue;
    seen.add(name);
    added.push(piece.trim());
  }
  const separator = !existing.trim() || /[,;\n]\s*$/.test(existing) ? "" : ", ";
  const value = existing + separator + added.join(", ");
  if (value.length > 4000) return { error: "Список длиннее 4000 символов. Сократите его." };
  if (!added.length) return { error: "Добавьте хотя бы один новый продукт." };
  return { value, count: added.length };
}
