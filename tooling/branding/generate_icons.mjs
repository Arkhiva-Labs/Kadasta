import { mkdir, readFile, copyFile, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const sourcePng = join(repo, 'design', 'brand', 'current', 'kadasta-logo.png');
const browserBranding = join(repo, 'browser', 'kadasta', 'branding');
const metadataPath = join(repo, 'artifacts', 'branding', 'icons.json');
const previewPath = join(repo, 'artifacts', 'branding', 'app-icons.png');

const pngSizes = [16, 24, 32, 48, 64, 128, 256, 512, 1024];
const icoSizes = [16, 20, 24, 32, 40, 48, 64, 128, 256];

function icoFromPngs(entries) {
  const header = Buffer.alloc(6);
  header.writeUInt16LE(0, 0); // reserved
  header.writeUInt16LE(1, 2); // icon type
  header.writeUInt16LE(entries.length, 4);
  const directory = Buffer.alloc(entries.length * 16);
  let offset = header.length + directory.length;
  const payloads = [];
  entries.forEach(({ size, png }, index) => {
    const at = index * 16;
    directory.writeUInt8(size === 256 ? 0 : size, at);
    directory.writeUInt8(size === 256 ? 0 : size, at + 1);
    directory.writeUInt8(0, at + 2); // palette
    directory.writeUInt8(0, at + 3); // reserved
    directory.writeUInt16LE(1, at + 4); // color planes
    directory.writeUInt16LE(32, at + 6); // bits per pixel
    directory.writeUInt32LE(png.length, at + 8);
    directory.writeUInt32LE(offset, at + 12);
    payloads.push(png);
    offset += png.length;
  });
  return Buffer.concat([header, directory, ...payloads]);
}

async function main() {
  const source = await readFile(sourcePng);
  const sourceInfo = await sharp(source).metadata();
  if (sourceInfo.width !== 1254 || sourceInfo.height !== 1254 || sourceInfo.channels !== 4) throw new Error('Expected canonical 1254x1254 RGBA source PNG');

  await mkdir(browserBranding, { recursive: true });
  await mkdir(dirname(metadataPath), { recursive: true });
  await copyFile(sourcePng, join(browserBranding, 'kadasta.png'));

  const pngs = new Map();
  for (const size of [...new Set([...pngSizes, ...icoSizes])]) {
    const png = await sharp(source).resize(size, size).png().toBuffer();
    pngs.set(size, png);
    if (pngSizes.includes(size)) await writeFile(join(browserBranding, `kadasta-${size}.png`), png);
  }

  const ico = icoFromPngs(icoSizes.map((size) => ({ size, png: pngs.get(size) })));
  await writeFile(join(browserBranding, 'kadasta.ico'), ico);

  const proofSvg = `<svg xmlns="http://www.w3.org/2000/svg" width="720" height="300" viewBox="0 0 720 300">
  <rect width="720" height="300" fill="#F7F5EF"/>
  <rect x="24" y="24" width="320" height="252" rx="20" fill="#FFFFFF" stroke="#D8DDD7"/>
  <rect x="376" y="24" width="320" height="252" rx="20" fill="#FFFFFF" stroke="#D8DDD7"/>
  <text x="48" y="58" font-family="sans-serif" font-size="16" fill="#173C34">128 px</text>
  <text x="400" y="58" font-family="sans-serif" font-size="16" fill="#173C34">256 px</text>
  <image x="116" y="74" width="160" height="160" href="data:image/png;base64,${pngs.get(128).toString('base64')}"/>
  <image x="456" y="74" width="160" height="160" href="data:image/png;base64,${pngs.get(256).toString('base64')}"/>
</svg>`;
  await sharp(Buffer.from(proofSvg)).png().toFile(previewPath);

  const checks = {};
  for (const size of pngSizes) {
    const info = await sharp(pngs.get(size)).metadata();
    checks[size] = { width: info.width, height: info.height, channels: info.channels, format: info.format };
  }
  const metadata = {
    source: 'design/brand/current/kadasta-logo.png',
    sourceViewBox: sourceInfo.width && sourceInfo.height ? [sourceInfo.width, sourceInfo.height] : [1254, 1254],
    sourceFormat: sourceInfo.format,
    transparentCanvas: true,
    renderer: `sharp ${sharp.versions.sharp}`,
    pngSizes,
    icoSizes,
    outputs: {
      pngSourceCopy: 'browser/kadasta/branding/kadasta.png',
      pngDirectory: 'browser/kadasta/branding',
      ico: 'browser/kadasta/branding/kadasta.ico',
      proof: 'artifacts/branding/app-icons.png'
    },
    pngChecks: checks,
    icoBytes: ico.length
  };
  await writeFile(metadataPath, `${JSON.stringify(metadata, null, 2)}\n`, 'utf8');
  console.log(JSON.stringify(metadata));
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
