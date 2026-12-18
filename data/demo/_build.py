# -*- coding: utf-8 -*-
"""用素材拼一条 demo 视频：真实界面截图 + 系统中文旁白 + 字幕。

不做生成式画面——老板要看的是工具本身，任何 AI 编出来的界面都是假证据。
画面 = 真实截图（Playwright 2x 抓取）→ 深色画框 → 缓慢微推；
声音 = Windows 本地语音合成（Kangkang），不联网；
合成 = ffmpeg（imageio-ffmpeg 自带）。
"""
import os
import shutil
import subprocess
import wave

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, 'shots')
VO = os.path.join(HERE, 'vo')
SEG = os.path.join(HERE, 'seg')
TTS_PS1 = os.path.join(HERE, '_tts.ps1')

W, H = 1920, 1080
BG = (11, 13, 17)
INK = (240, 242, 246)
DIM = (140, 146, 158)
ACCENT = (90, 92, 98)

FONT = 'C:/Windows/Fonts/msyh.ttc'
FONT_BOLD = 'C:/Windows/Fonts/msyhbd.ttc'

# 版式：上方 880px 放真实界面，下方 200px 纯黑放字幕，字幕绝不压内容
SHOT_H = 880

SCENES = [
    {
        'id': '02_home',
        'shot': '01_home.png',
        'crop': (0, 0, 3200, 1800),      # 2x 物理像素：只取首页上半段（多项目一览）
        'chapter': '01 / 项目一览',
        'voice': '六个在跑的项目，打开就是真实状态。数据每天自动同步，不用再等人来问。',
        'caption': ['六个在跑的项目，打开就是真实状态', '数据每天自动同步，不用再等人来问'],
    },
    {
        'id': '03_risk',
        'shot': '03_risk.png',
        'crop': None,
        'chapter': '02 / 风险决策',
        'voice': '最大的风险是什么、为什么、谁在处理、会不会影响交付。四个问题，一张卡回答，每条都带 CR 单号。',
        'caption': ['最大的风险是什么、为什么、谁在处理、会不会影响交付',
                    '四个问题一张卡，每条都带 CR 单号作证据'],
    },
    {
        'id': '04_gate',
        'shot': '04_gate.png',
        'crop': None,
        'chapter': '03 / 阶段门禁',
        'voice': '每个阶段的准入项写进系统。能自动判的自动判，判不了的必须有人签，签完留痕。',
        'caption': ['每个 NPI 阶段的准入项写进系统',
                    '能自动判的自动判，判不了的必须有人签，签完留痕'],
    },
    {
        'id': '05_outcome',
        'shot': '06_outcome_open.png',
        'crop': None,
        'chapter': '04 / 转型成效',
        'voice': '每周只算四个数字：提前摆出多少事、关掉多少、省下多少小时、签了几次。不是生成了多少报告。',
        'caption': ['每周只算四个数字：提前量、关闭数、省下的工时、签核次数',
                    '不是生成了多少报告'],
    },
]

INTRO = {
    'title': '项目状态助手',
    'sub': '从汇报进度，到管理交付',
    'foot': 'v13.3 · 真实数据来自 eDART',
}

OUTRO = {
    'lines': [
        ('Standardize before automate', '先把标准和证据定清楚，再谈自动化'),
        ('Insight before reporting', '先回答风险，再汇整数据'),
        ('Outcome before activity', '先看结果，再看做了多少事'),
    ],
    'voice': '标准化，再自动化；先洞察，再汇报；看成果，不看活动量。',
}


def font(size, bold=False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size)


def text_center(draw, box, text, fnt, fill):
    x0, y0, x1, y1 = box
    tw = draw.textlength(text, font=fnt)
    bbox = draw.textbbox((0, 0), text, font=fnt)
    th = bbox[3] - bbox[1]
    draw.text((x0 + (x1 - x0 - tw) / 2, y0 + (y1 - y0 - th) / 2 - bbox[1]), text, font=fnt, fill=fill)


def base_canvas(chapter=''):
    im = Image.new('RGB', (W, H), BG)
    d = ImageDraw.Draw(im)
    if chapter:
        d.text((140, 56), chapter, font=font(24), fill=DIM)
    d.text((W - 140, 56), '项目状态助手  v13.3', font=font(22), fill=DIM,
           anchor='ra')
    # 顶部一条极细分隔线
    d.line([(140, 96), (W - 140, 96)], fill=(28, 32, 40), width=1)
    return im, d


def build_frame(scene):
    """真实界面贴进上方画面区（宽度铺满、从上往下读，超高只留上部）。"""
    im = Image.open(os.path.join(SHOTS, scene['shot'])).convert('RGB')
    if scene.get('crop'):
        im = im.crop(scene['crop'])
    scale = W / float(im.width)
    im = im.resize((W, max(1, int(round(im.height * scale)))), Image.LANCZOS)
    canvas = Image.new('RGB', (W, H), BG)
    if im.height > SHOT_H:
        im = im.crop((0, 0, W, SHOT_H))
        canvas.paste(im, (0, 0))
    else:
        canvas.paste(im, (0, (SHOT_H - im.height) // 2))
    d = ImageDraw.Draw(canvas)
    d.line([(0, SHOT_H), (W, SHOT_H)], fill=(26, 30, 38), width=1)
    out = os.path.join(SEG, 'frame_%s.png' % scene['id'])
    canvas.save(out)
    return out


def build_caption(lines):
    """字幕条：只画在下方黑区，两行白字带浅阴影。"""
    im = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fnt = font(36)
    for idx, line in enumerate(lines):
        tw = d.textlength(line, font=fnt)
        x = (W - tw) / 2
        y = 928 + idx * 58
        d.text((x + 1, y + 2), line, font=fnt, fill=(0, 0, 0, 170))
        d.text((x, y), line, font=fnt, fill=(238, 241, 246, 255))
    out = os.path.join(SEG, 'cap_%05d.png' % (abs(hash(tuple(lines))) % 99999))
    im.save(out)
    return out


def build_intro():
    im, d = base_canvas('')
    text_center(d, (0, 380, W, 470), INTRO['title'], font(76, True), INK)
    text_center(d, (0, 486, W, 540), INTRO['sub'], font(34), DIM)
    text_center(d, (0, 620, W, 660), INTRO['foot'], font(20), ACCENT)
    out = os.path.join(SEG, 'frame_intro.png')
    im.save(out)
    return out


def build_outro():
    im, d = base_canvas('')
    y = 300
    for en, cn in OUTRO['lines']:
        d.text((260, y), en, font=font(46, True), fill=INK)
        d.text((262, y + 60), cn, font=font(26), fill=DIM)
        y += 160
    out = os.path.join(SEG, 'frame_outro.png')
    im.save(out)
    return out


def tts(name, text, rate=0):
    txt = os.path.join(VO, '%s.txt' % name)
    wav = os.path.join(VO, '%s.wav' % name)
    with open(txt, 'w', encoding='utf-8') as fh:
        fh.write(text)
    ps = shutil.which('pwsh') or shutil.which('powershell') or 'powershell'
    subprocess.run([ps, '-NoProfile', '-ExecutionPolicy', 'Bypass',
                    '-File', TTS_PS1, '-TextFile', txt, '-OutFile', wav,
                    '-Rate', str(rate)], check=True, capture_output=True)
    with wave.open(wav) as w:
        return wav, w.getnframes() / float(w.getframerate())


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def render_segment(frame_png, cap_png, wav, dur, out, fade_in=0.35, fade_out=0.35):
    ff = ffmpeg()
    zoom = ("zoompan=z='min(zoom+0.00012,1.045)':d=1:x='iw/2-(iw/zoom/2)':"
            "y='ih/2-(ih/zoom/2)':s=%dx%d:fps=30" % (W, H))
    fi = 'fade=t=in:st=0:d=%s,' % fade_in if fade_in else ''
    fo = ',fade=t=out:st=%s:d=%s' % (max(0, dur - fade_out), fade_out) if fade_out else ''
    inputs = ['-loop', '1', '-framerate', '30', '-t', str(dur), '-i', frame_png]
    if cap_png:
        inputs += ['-loop', '1', '-framerate', '30', '-t', str(dur), '-i', cap_png]
        chain = ('[0:v]' + zoom + '[z];'
                 '[z][1:v]overlay=0:0,' + fi + 'format=yuv420p' + fo + '[v]')
        audio_idx = 2
    else:
        chain = '[0:v]' + zoom + ',' + fi + 'format=yuv420p' + fo + '[v]'
        audio_idx = 1
    # fade 必须作用在 yuv 上，故先 format 再 fade；顺序在 chain 里已按需排好

    if wav:
        inputs += ['-i', wav]
    else:
        inputs += ['-f', 'lavfi', '-t', str(dur), '-i', 'anullsrc=r=44100:cl=stereo']

    cmd = ([ff, '-y'] + inputs +
           ['-filter_complex', chain,
            '-map', '[v]', '-map', '%d:a' % audio_idx,
            '-t', str(dur), '-r', '30', '-c:v', 'libx264', '-preset', 'medium',
            '-crf', '19', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
            '-ar', '44100', '-ac', '2', '-movflags', '+faststart', out])
    subprocess.run(cmd, check=True, capture_output=True)
    return out


def main():
    for d in (VO, SEG):
        os.makedirs(d, exist_ok=True)

    segments = []

    # 片头：5 秒，无旁白
    intro = build_intro()
    segments.append(render_segment(intro, None, None, 3.5,
                                   os.path.join(SEG, 's00.mp4')))

    for i, sc in enumerate(SCENES, start=1):
        frame = build_frame(sc)
        cap = build_caption(sc['caption'])
        wav, secs = tts(sc['id'], sc['voice'])
        dur = round(secs + 1.2, 2)
        print('%s  voice=%.2fs  seg=%.2fs' % (sc['id'], secs, dur))
        segments.append(render_segment(frame, cap, wav, dur,
                                       os.path.join(SEG, 's%02d.mp4' % i)))

    # 片尾：文字板 + 一句旁白
    outro = build_outro()
    wav, secs = tts('outro', OUTRO['voice'])
    dur = round(secs + 1.6, 2)
    segments.append(render_segment(outro, None, wav, dur,
                                   os.path.join(SEG, 's99.mp4')))

    # 拼接
    lst = os.path.join(SEG, 'concat.txt')
    with open(lst, 'w', encoding='utf-8') as fh:
        for s in segments:
            fh.write("file '%s'\n" % s.replace('\\', '/'))
    out = os.path.join(HERE, 'demo.mp4')
    subprocess.run([ffmpeg(), '-y', '-f', 'concat', '-safe', '0', '-i', lst,
                    '-c', 'copy', '-movflags', '+faststart', out], check=True,
                   capture_output=True)
    print('DONE', out, round(os.path.getsize(out) / 1e6, 1), 'MB')


if __name__ == '__main__':
    main()