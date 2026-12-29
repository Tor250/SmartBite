import { checkHeader } from "./photo-input";

export type Card = { title: string; minutes: number | null; steps: number };
export type Palette = "paper" | "olive";

export function centerCrop(width: number, height: number) {
  if (![width,height].every(x => Number.isInteger(x) && x > 0 && x <= 10000) || width * height > 24000000)
    throw new Error("size");
  const w = Math.min(width, height * 4 / 3), h = Math.min(height, width * 3 / 4);
  return [(width - w) / 2, (height - h) / 2, w, h] as const;
}

export function linesFor(title: string, fits: (s: string) => boolean) {
  const clean = title.replace(/[\u202a-\u202e\u2066-\u2069]/g, "").trim().replace(/\s+/g," ");
  const lines: string[] = [];
  let row = "";
  for (const word of clean.split(" ")) {
    const next = row ? row + " " + word : word;
    if (fits(next)) { row = next; continue; }
    if (row) lines.push(row);
    row = "";
    for (const letter of word) {
      if (row && !fits(row + letter)) { lines.push(row); row = ""; }
      row += letter;
    }
  }
  if (row) lines.push(row);
  if (lines.length > 3) {
    const last = [...lines[2]];
    while (last.length && !fits(last.join("") + "…")) last.pop();
    lines[2] = last.join("").trimEnd() + "…";
  }
  return lines.slice(0, 3);
}

export async function makeCover(file: File, data: Card, palette: Palette, signal: AbortSignal) {
  if (file.size < 1 || file.size > 10 * 1024 * 1024) throw new Error("size");
  checkHeader(file.type, await file.slice(0, 262144).arrayBuffer());
  signal.throwIfAborted();
  const surface = document.createElement("canvas");
  const bitmap = await createImageBitmap(file);
  try {
    signal.throwIfAborted();
    const crop = centerCrop(bitmap.width, bitmap.height);
    surface.width = 1080; surface.height = 1350;
    const c = surface.getContext("2d");
    if (!c) throw new Error("canvas");
    const paper = palette === "paper";
    const ink = paper ? "#263b31" : "#fffcf4", accent = paper ? "#aa4128" : "#f8c398";
    c.fillStyle = paper ? "#fcf4e3" : "#213c33";
    c.fillRect(0, 0, 1080, 1350);
    c.fillStyle = ink;
    c.font = "bold 50px Georgia, serif";
    c.fillText("SmartBite", 60, 84);
    c.fillStyle = accent;
    c.font = "bold 27px sans-serif";
    c.textAlign = "right";
    c.fillText("НА МОЕЙ КУХНЕ", 1020, 82);
    c.textAlign = "left";
    c.drawImage(bitmap, ...crop, 60, 126, 960, 720);
    c.fillStyle = ink;
    c.font = "bold 82px Georgia, serif";
    const lines = linesFor(data.title, line => c.measureText(line).width <= 958);
    lines.forEach((s, i) => c.fillText(s, 60, 952 + i * 95));
    c.fillStyle = accent;
    c.fillRect(60, 1206, 960, 3);
    c.font = "bold 34px sans-serif";
    c.fillText([data.minutes ? "~ " + data.minutes + " мин" : "", "Шагов: " + data.steps].filter(Boolean).join("   /   "), 60, 1288);
    c.textAlign = "right";
    c.fillText("mysmartbite.ru", 1020, 1288);
  } finally {
    bitmap.close();
  }
  const image = await new Promise<Blob>((resolve,reject) => surface.toBlob(blob =>
    blob ? resolve(blob) : reject(new Error("encode")), "image/jpeg", .91));
  signal.throwIfAborted();
  return image;
}
