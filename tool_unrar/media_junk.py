"""对用户主动选择的目录做离线抽帧复核。普通扫描和自动清理不运行此分析。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Sequence

from .download_junk import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MIB, DownloadFile, folded, identity
from .media_ocr import TextLine, open_reader
from .progress import report_progress

SAMPLE_POINTS = (.20, .50, .80)
VERIFY_POINTS = (.08, .17, .29, .39, .52, .64, .76, .92)
MAX_IMAGE_BYTES = 8 * MIB
MAX_REVIEW_ROWS = 2000
QR_WORDS = {"扫码", "掃碼", "下载", "下載", "注册", "充值"}
MAX_PIXELS = 36_000_000
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,asf,mpeg,mpegts,flv,rm"
BRAND = re.compile(r"www\.|https?://|@[a-z0-9_]{4,}|[a-z0-9-]{2,32}\.(?:com|cn|cc|net|me|xyz|ag|app|tv|top|vip|org|site|live|bet|fun|su|club|io|co|pro|icu|ink|one|lol)\b")
PROMOTION = re.compile(r"注册|註冊|首存|首充|充值|投注|下注|博彩|赌场|彩金|扫码|掃碼|下载|下載|点击|點擊|领取|安装|安裝|加微|加群|购买|購買|客服|邀请码|优惠|優惠|送彩金|开户")
CONTEXT = re.compile(r"网址|網址|地址|官方|二维码|二維碼|直播|福利|游戏|遊戲|免费|免費|会员|會員|棋牌|优惠|平台|推广|体验|彩票|永久|发布|导航|app|安卓|體驗|代理|官网|澳门|红包|广告|体育|真人")


@dataclass(frozen=True)
class FrameEvidence:
    promotion: bool
    heavy_mark: bool
    brand: bool
    keywords: tuple[str, ...]
    coverage: float
    qr_site: str = ""


def assess_text(lines: Sequence[TextLine], width: int, height: int) -> FrameEvidence:
    """按画面比例衡量文字外接框。字幕和单一角标不作为大面积水印。"""
    labels = []
    words = set()
    context = set()
    for line in lines:
        text = "".join(line.text.lower().split()).replace("。", ".").replace("．", ".")
        if BRAND.search(text):
            labels.append(line)
        words.update(PROMOTION.findall(text))
        context.update(CONTEXT.findall(text))
    area = max((line.width * line.height / (width * height) for line in labels), default=0.)
    separated = any(
        abs(a.x - b.x) > width * .32 or abs(a.y - b.y) > height * .32
        for i, a in enumerate(labels) for b in labels[i + 1:]
    )
    central = any(
        line.width >= width * .30 and line.height >= height * .045
        and .22 * height < line.y + line.height / 2 < .78 * height for line in labels
    )
    promo = bool(words and (labels or context.difference(words) or len(words) >= 2 or words & {"加微", "首存", "彩金", "送彩金"}))
    return FrameEvidence(promo, separated or central or area >= .045, bool(labels),
                         tuple(sorted(words | context)), area)


def _fixed_marks(images) -> bool:
    """检查多处持续的高对比度角标。忽略静止画面、竖屏黑边和单处字幕。"""
    from PIL import ImageChops, ImageStat

    if len(images) < 3:
        return False
    gray = [image.convert("L") for image in images]
    if ImageStat.Stat(ImageChops.difference(gray[0], gray[-1])).mean[0] < 15:
        return False
    w, h = gray[0].size
    mask = None
    for frame in gray:
        edges = ImageChops.difference(frame.crop((0, 0, w - 2, h)), frame.crop((2, 0, w, h)))
        contrast = edges.point(lambda x: 255 if x > 48 else 0)
        stable = ImageChops.difference(frame, gray[0]).crop((1, 0, w - 1, h)).point(lambda x: 255 if x < 22 else 0)
        part = ImageChops.darker(stable, contrast)
        mask = part if mask is None else ImageChops.darker(mask, part)
    # 将四角分别计数。两个角同时有多列密集文字边缘才有参考意义。
    corners = 0
    for x in (0, w - 2 - w // 3):
        for y in (0, h - h // 4):
            crop = mask.crop((x, y, x + w // 3, y + h // 4))
            columns, rows = crop.getprojection()
            if sum(columns) >= 70 and sum(rows) >= 10 and crop.histogram()[255] >= 260:
                corners += 1
    return corners >= 2


def _sample_short_video(media, stream, length, points, size):
    """短片可能全程只有一个关键帧。按时间顺序采样，限制解码帧数和总像素。"""
    start = stream.start_time or 0
    targets = iter(start + int(length * point) for point in points)
    target = next(targets, None)
    stream.codec_context.skip_frame = "DEFAULT"
    media.seek(start, stream=stream, backward=True)
    images = []
    pixels = 0
    for index, frame in enumerate(media.decode(stream)):
        pixels += frame.width * frame.height
        if index >= 720 or pixels > 1_500_000_000:
            break
        if frame.pts is None or frame.pts < target:
            continue
        images.append(frame.reformat(width=size[0], height=size[1], format="rgb24").to_image())
        target = next(targets, None)
        while target is not None and target <= frame.pts:
            target = next(targets, None)
        if target is None:
            break
    return images


def _extract_frames(path: Path, points):
    """限制本机容器格式与像素。一个关键帧不能重复作为多次命中。"""
    import av

    frames, seen = [], set()
    with path.open("rb") as file, av.open(file, mode="r", buffer_size=256 * 1024, options={
        "protocol_whitelist": "pipe", "format_whitelist": FORMATS,
        "probesize": "1000000", "analyzeduration": "2000000",
    }) as media:
        stream = next(stream for stream in media.streams.video if not (stream.disposition & stream.disposition.attached_pic))
        codec = stream.codec_context
        if not 0 < codec.width * codec.height <= MAX_PIXELS:
            raise ValueError("视频尺寸不符合识别范围")
        codec.thread_count = 1
        codec.skip_frame = "NONKEY"
        length = stream.duration or int(media.duration / av.time_base / stream.time_base)
        if length <= 0:
            raise ValueError("无法读取时长")
        size = (896, 504) if codec.width >= codec.height else (504, 896)
        for pos in points:
            media.seek((stream.start_time or 0) + int(length * pos), stream=stream, backward=True)
            frame = next(media.decode(stream), None)
            if frame is None or frame.pts is None or frame.pts in seen:
                continue
            seen.add(frame.pts)
            frames.append(frame.reformat(width=size[0], height=size[1], format="rgb24").to_image())
        if len(frames) < len(points) and length * stream.time_base <= 30 and path.stat().st_size <= 128 * MIB:
            fallback = _sample_short_video(media, stream, length, points, size)
            if len(fallback) > len(frames):
                return fallback
    return frames


def _qr_site(image):
    """只比对二维码中的网站主机名，不访问、保存或展示原链接。"""
    from urllib.parse import urlsplit
    try:
        import zxingcpp
    except (ImportError, OSError):
        return ""
    for code in zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode):
        if not code.valid or not code.text.lower().startswith(("https://", "http://")):
            continue
        try:
            return urlsplit(code.text).hostname or ""
        except ValueError:
            continue
    return ""


def classify_video(frames, fixed, options):
    """二次复核以实际采样帧数为分母，要求多时段共同出现证据。"""
    count = len(frames)
    if count < 3:
        return []
    ads = sum(f.promotion for f in frames)
    marks = sum(f.heavy_mark for f in frames)
    words = sorted({word for f in frames for word in f.keywords})
    details = []
    sites = {f.qr_site for f in frames if f.qr_site}
    qr_hits = max((sum(f.qr_site == site for f in frames) for site in sites
                   if sum(f.qr_site == site and bool(set(f.keywords) & QR_WORDS) for f in frames) >= 2), default=0)
    if options.video_ads and qr_hits * 2 >= count:
        details.append(("video_ad", f"扫码推广反复出现，{qr_hits}/{count} 帧指向同一网站",
                        ("同时识别到扫码、下载、注册或充值引导。未访问二维码链接。",)))
    elif options.video_ads and ads >= 2 and ads * 2 >= count:
        details.append(("video_ad", f"推广文字反复出现，{ads}/{count} 帧命中",
                        ("出现的推广词有 " + "、".join(words[:8]),)))
    if options.video_watermarks and (marks >= 2 and marks * 2 >= count or fixed):
        title = f"大面积或多处水印，{marks}/{count} 帧命中" if marks * 2 >= count else "不同角落反复出现固定标识"
        explanation = [f"复核了 {count} 个不同时间点，文字框最大占画面 {max(f.coverage for f in frames):.1%}。"]
        if fixed:
            explanation.append("两个以上角落有持续的密集边缘，可能包括原始台标，建议核对后再选择。")
        details.append(("video_watermark", title, tuple(explanation)))
    return details


def inspect_video(item, reader, options):
    def sample(points):
        images = _extract_frames(item.path, points)
        if len(images) < 3:
            raise ValueError("独立关键帧不足")
        results = [assess_text(reader.read(image) if reader else (), *image.size) for image in images]
        if options.video_ads and any(set(f.keywords) & QR_WORDS for f in results):
            results = [replace(f, qr_site=_qr_site(image)) for f, image in zip(results, images)]
        return results, options.video_watermarks and _fixed_marks(images)

    frames, fixed = sample(SAMPLE_POINTS)
    if not (fixed or any(f.promotion or f.brand or f.qr_site for f in frames)):
        return []
    return classify_video(*sample(VERIFY_POINTS), options)


def inspect_poster(item, reader):
    from PIL import Image

    with Image.open(item.path) as source:
        if source.width * source.height > MAX_PIXELS:
            raise ValueError("图片像素过多")
        source.thumbnail((1250, 1250))
        frame = source.convert("RGB")
        lines = reader.read(frame)
        finding = assess_text(lines, *source.size)
    name = folded(item.path.stem)
    hint = PROMOTION.search(name) or CONTEXT.search(name) or BRAND.search(name)
    if (PROMOTION.search(name) or re.search("网址|最新.*地址|永久.*地址", name)) and _qr_site(frame):
        return [("poster_ad", "推广名称与网站二维码同时命中", ("只核对二维码是否含网站链接，未访问或保存链接。",))]
    if finding.promotion or (hint and finding.keywords and (finding.brand or len(finding.keywords) >= 2)):
        return [("poster_ad", "图片含推广文字或站点引导", ("出现的推广词有 " + "、".join(finding.keywords[:8]),))]
    return []


def analyze_media(files: Sequence[DownloadFile], options, result) -> None:
    """复用目录盘点和候选回调。只保留汇总证据，不记录原始画面与整段文字。"""
    reader = open_reader()
    try:
        import av
    except (ImportError, OSError):
        av = None
    stats = result.media_stats
    stats.update(videos=0, images=0, skipped=0, errors=0, ocr=bool(reader), decoder=bool(av), review=[])
    videos = options.video_ads or options.video_watermarks
    selected = [item for item in files if
                (videos and item.path.suffix.lower() in VIDEO_EXTENSIONS)
                or (options.poster_ads and item.path.suffix.lower() in IMAGE_EXTENSIONS)]
    if not reader:
        result.warnings.append("中文文字识别不可用，已跳过推广文字和网址识别。请检查本机中文识别组件。")
    if videos and not av:
        result.warnings.append("未安装 PyAV 解码组件，已跳过视频。")
    for index, item in enumerate(selected):
        is_video = item.path.suffix.lower() in VIDEO_EXTENSIONS
        report_progress("复核视频广告和水印" if is_video else "识别图片推广文字",
                        index, len(selected), item.path, f"已发现 {len(result.matches)} 项", "个文件")
        if (is_video and not (av and (reader or options.video_watermarks))) or (
            not is_video and (not reader or item.size > MAX_IMAGE_BYTES)
        ):
            stats["skipped"] += 1
            continue
        try:
            if identity(item.path) != item.fingerprint or item.path.resolve(strict=True) != item.path:
                raise ValueError("文件已变化")
            hits = inspect_video(item, reader, options) if is_video else inspect_poster(item, reader)
            if identity(item.path) != item.fingerprint or item.path.resolve(strict=True) != item.path:
                raise ValueError("识别期间文件变化")
        except Exception as error:
            # 单个媒体损坏或系统识别组件失败时继续扫描其他文件。
            stats["errors"] += 1
            if len(stats["review"]) < MAX_REVIEW_ROWS:
                try:
                    if identity(item.path) == item.fingerprint and item.path.resolve(strict=True) == item.path:
                        stats["review"].append({
                            "path": str(item.path), "size": item.size, "kind": "视频" if is_video else "图片",
                            "reason": f"未能可靠读取，需人工核对（{type(error).__name__}）",
                            # 转为文本，避免浏览器丢失长整数形式的文件编号和纳秒时间。
                            "fingerprint": json.dumps(item.fingerprint),
                        })
                except (OSError, ValueError):
                    pass
            continue
        stats["videos" if is_video else "images"] += 1
        for category, reason, details in hits:
            result.record(item, category, reason, details)
    if stats["errors"] or stats["skipped"]:
        result.warnings.append(f"有 {stats['errors']} 项无法解码、关键帧不足或已变化，另跳过 {stats['skipped']} 项。"
                               "图片上限为 8 MB，未识别的文件不参与本轮判定。")
    report_progress("媒体检查完成", len(selected), len(selected), unit="个文件")
