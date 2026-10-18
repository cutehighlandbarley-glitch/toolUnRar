// 从同一份矢量图生成网页图片和多尺寸 Windows 图标，避免不同入口的图形不一致。
const fs = require("node:fs");
const path = require("node:path");
const sharp = require("sharp");

async function buildIcon() {
  const directory = path.resolve(__dirname, "../tool_unrar/web");
  const source = fs.readFileSync(path.join(directory, "app-icon.svg"));
  const sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256];
  const images = await Promise.all(sizes.map((size) => sharp(source, { density: 384 })
    .resize(size, size).png().toBuffer()));
  const header = Buffer.alloc(6 + sizes.length * 16);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(sizes.length, 4);
  let offset = header.length;
  sizes.forEach((size, index) => {
    const entry = 6 + index * 16;
    header[entry] = size === 256 ? 0 : size;
    header[entry + 1] = size === 256 ? 0 : size;
    header.writeUInt16LE(1, entry + 4);
    header.writeUInt16LE(32, entry + 6);
    header.writeUInt32LE(images[index].length, entry + 8);
    header.writeUInt32LE(offset, entry + 12);
    offset += images[index].length;
  });
  fs.writeFileSync(path.join(directory, "app-icon.ico"), Buffer.concat([header, ...images]));
  fs.writeFileSync(path.join(directory, "app-icon.png"), images.at(-1));
  console.log(`图标已生成：${sizes.join("、")} 像素，网页与桌面共用矢量源文件`);
}

buildIcon().catch((error) => {
  console.error(`图标生成失败：${error.message}`);
  process.exitCode = 1;
});
