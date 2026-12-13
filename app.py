import os, json, threading, time, asyncio, subprocess, re, random, requests, gc, math, struct, wave
import telebot
import google.generativeai as genai
from flask import Flask
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

BOT_TOKEN = os.environ.get("BOT_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

genai.configure(api_key=GEMINI_API_KEY)
bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

GEMINI_MODELS = ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-flash-latest", "gemini-2.0-flash-lite"]

VOICES = ["hi-IN-SwaraNeural", "hi-IN-MadhurNeural", "en-US-AriaNeural", "en-US-GuyNeural"]
voice = "hi-IN-SwaraNeural"
try:
    if os.path.exists("voice_config.json"):
        voice = json.load(open("voice_config.json")).get("voice", voice)
except:
    pass

state = {}
video_lock = threading.Lock()

CARTOON_STYLE = "cute 2D cartoon for kids, children's storybook illustration, vibrant colors, soft shading, friendly cute characters, same characters in every scene, 16:9"
REAL_STYLE = "realistic cinematic photo, natural lighting, detailed, same characters in every scene, 16:9"
FONT_PATH = "font.ttf"
STYLE_FILE = "ref_style.txt"
REF_IMAGE_FILE = "ref_image.jpg"

def cleanup():
    for f in os.listdir("."):
        if f.startswith(("scene_", "audio_", "seg_")) or f in ["final.mp4", "final_music.mp4", "final_small.mp4", "list.txt"]:
            try:
                os.remove(f)
            except:
                pass
    gc.collect()

def ask_gemini(prompt):
    last = None
    for name in GEMINI_MODELS:
        try:
            print(f"Trying model: {name}")
            m = genai.GenerativeModel(name)
            r = m.generate_content(prompt)
            if r and r.text:
                print(f"Model success: {name}")
                return r.text
        except Exception as e:
            print(f"Model {name} failed: {e}")
            last = e
    print(f"All Gemini models failed: {last}")
    return None

def fallback_script(topic, lang, style_suffix):
    if lang == "English":
        texts = [f"This is the story of {topic}.", "Once upon a time, a small rabbit lived in a forest.", "One day he met a slow tortoise.", "The rabbit laughed and said, I am very fast.", "The tortoise said, let us have a race.", "The race started and rabbit ran very fast.", "Rabbit slept under a tree thinking he will win.", "Tortoise walked slowly but never stopped."]
    else:
        texts = [f"Ye kahani hai {topic} ki.", "Ek samay ki baat hai, ek chota khargosh jungle me rehta tha.", "Ek din uski mulakat ek kachhue se hui.", "Khargosh hasa aur bola, mai bahut tez hu.", "Kachhua bola, chalo daud lagate hai.", "Daud shuru hui, khargosh bahut tez bhaga.", "Khargosh ped ke neeche so gaya, socha jeet pakki hai.", "Kachhua dheere dheere chalta raha, ruka nahi."]
    return [{"text": t, "image": t} for t in texts]

def get_style_from_ref(ref_text, style_type):
    default = CARTOON_STYLE if style_type != "Real" else REAL_STYLE
    if ref_text:
        prompt = f"Analyze this kids video transcript and give ONE line English image style for making similar cartoon images. Include character type, art style, colors. Return ONLY that one line, no extra text.\nTranscript: {ref_text[:800]}"
        txt = ask_gemini(prompt)
        if txt and len(txt) > 10:
            line = txt.strip().split("\n")[0][:200]
            style = line + ", same characters in every scene, 16:9"
            try:
                open(STYLE_FILE, "w").write(style)
            except:
                pass
            return style
    try:
        if os.path.exists(STYLE_FILE):
            saved = open(STYLE_FILE).read().strip()
            if saved:
                return saved
    except:
        pass
    return default

def get_script(topic, lang, ref_text, style_suffix):
    prompt = f"""Topic: {topic}
Language: {lang}
Style: {style_suffix}
Reference transcript: {ref_text[:500] if ref_text else 'none'}
Make 8 scenes for a YouTube kids video. First scene must be a strong hook. Each scene text 8-12 words only.
IMPORTANT: Define main characters first. Repeat the EXACT same character description word-for-word in every image prompt so characters look same in all scenes.
Return ONLY a JSON array of objects, no markdown. Example: [{{"text": "scene text here", "image": "image prompt here in English with same characters"}}]"""
    txt = ask_gemini(prompt)
    if not txt:
        return fallback_script(topic, lang, style_suffix)
    try:
        clean = txt.strip().replace("```json", "").replace("```", "")
        data = json.loads(clean)
        if isinstance(data, list) and len(data) >= 3:
            out = []
            for d in data[:8]:
                if isinstance(d, dict) and d.get("text"):
                    out.append({"text": str(d["text"]), "image": str(d.get("image", d["text"]))})
                elif isinstance(d, str):
                    out.append({"text": d, "image": d})
            if len(out) >= 3:
                return out
    except Exception as e:
        print(f"JSON parse fail: {e}")
    lines = [l.strip("-• ") for l in txt.split("\n") if l.strip()]
    if len(lines) >= 3:
        return [{"text": l, "image": l} for l in lines[:8]]
    return fallback_script(topic, lang, style_suffix)

def get_title_desc(topic, lang, scenes):
    prompt = f"Topic: {topic}\nLanguage: {lang}\nScenes: {scenes}\nGive Title on first line, then Description, then Tags separated by comma. Keep simple."
    txt = ask_gemini(prompt)
    if txt and len(txt) > 10:
        parts = txt.split("\n")
        title = parts[0][:100]
        desc = txt[:1000]
        return title, desc, topic
    return f"{topic} | Kahani", f"Watch this amazing story: {topic}\n\n#kahani #hindi #story", topic

def get_transcript(url):
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        m = re.search(r'(?:v=|youtu\.be/|shorts/|embed/)([\w-]{11})', url)
        if not m:
            return ""
        vid = m.group(1)
        t = YouTubeTranscriptApi.get_transcript(vid)
        return " ".join([x["text"] for x in t])[:1200]
    except Exception as e:
        print(f"Transcript fail: {e}")
        return ""

def get_font(size):
    try:
        if not os.path.exists(FONT_PATH):
            urls = ["https://raw.githubusercontent.com/googlefonts/noto-fonts/main/hinted/ttf/NotoSansDevanagari/NotoSansDevanagari-Regular.ttf"]
            for u in urls:
                try:
                    r = requests.get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
                    if r.status_code == 200 and len(r.content) > 10000:
                        open(FONT_PATH, "wb").write(r.content)
                        break
                except:
                    pass
        if os.path.exists(FONT_PATH):
            return ImageFont.truetype(FONT_PATH, size)
    except:
        pass
    try:
        return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", size)
    except:
        return ImageFont.load_default()

def draw_subtitle(img_path, text):
    try:
        im = Image.open(img_path).convert("RGB")
        w, h = im.size
        draw = ImageDraw.Draw(im)
        words = text.split()
        lines = []
        cur = ""
        for wd in words:
            if len(cur + " " + wd) < 42:
                cur = (cur + " " + wd).strip()
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
        lines = lines[:2]
        font = get_font(34)
        line_h = 42
        box_h = len(lines) * line_h + 20
        draw.rectangle([(0, h - box_h), (w, h)], fill=(0, 0, 0))
        y = h - box_h + 10
        for line in lines:
            try:
                bbox = draw.textbbox((0, 0), line, font=font)
                tw = bbox[2] - bbox[0]
            except:
                tw = len(line) * 18
            draw.text(((w - tw) / 2, y), line, fill=(255, 255, 255), font=font)
            y += line_h
        im.save(img_path, quality=85)
    except Exception as e:
        print(f"Subtitle fail: {e}")

def make_image(img_prompt, scene_text, idx, style_suffix, seed):
    fname = f"scene_{idx}.jpg"
    full_prompt = f"{img_prompt}, {style_suffix}"
    try:
        q = requests.utils.quote(full_prompt)
        url = f"https://image.pollinations.ai/prompt/{q}?width=1280&height=720&nologo=true&seed={seed}"
        r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200 and len(r.content) > 5000:
            open(fname, "wb").write(r.content)
            try:
                im = Image.open(fname)
                im = im.convert("RGB")
                im = im.resize((1280, 720))
                im.save(fname, quality=85)
            except:
                pass
            draw_subtitle(fname, scene_text)
            return fname
    except Exception as e:
        print(f"Image fail: {e}")
    img = Image.new("RGB", (1280, 720), (random.randint(50,150), random.randint(50,150), random.randint(50,150)))
    img.save(fname)
    draw_subtitle(fname, scene_text)
    return fname

def enhance_audio(inp):
    out = inp.replace(".mp3", "_enh.mp3")
    try:
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run([ffmpeg, "-y", "-i", inp, "-af", "loudnorm,volume=1.2,atempo=0.97", "-c:a", "libmp3lame", "-b:a", "128k", out], capture_output=True)
        if os.path.exists(out) and os.path.getsize(out) > 1000:
            return out
    except Exception as e:
        print(f"Enhance fail: {e}")
    return inp

def make_audio(text, lang, idx):
    fname = f"audio_{idx}.mp3"
    v = voice
    if lang == "English" and "hi-IN" in v:
        v = "en-US-AriaNeural"
    if lang in ["Hindi", "Hinglish"] and "en-US" in v:
        v = "hi-IN-SwaraNeural"
    try:
        import edge_tts
        asyncio.run(edge_tts.Communicate(text, v).save(fname))
        if os.path.exists(fname) and os.path.getsize(fname) > 1000:
            return enhance_audio(fname)
    except Exception as e:
        print(f"EdgeTTS fail: {e}")
    try:
        from gtts import gTTS
        gl = "en" if lang == "English" else "hi"
        gTTS(text=text, lang=gl).save(fname)
        return enhance_audio(fname)
    except Exception as e:
        print(f"gTTS fail: {e}")
    return None

def get_duration(path):
    try:
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        out = subprocess.run([ffmpeg, "-i", path], capture_output=True, text=True)
        m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", out.stderr)
        if m:
            return int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3))
    except:
        pass
    return 5

def make_segment(img, aud, idx, dur):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    out = f"seg_{idx}.mp4"
    motion = idx % 3
    fade_out_start = max(0, dur - 0.4)
    if motion == 0:
        vf = f"scale=1280:720,zoompan=z='min(zoom+0.0015,1.5)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720:fps=30,fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out_start}:d=0.4"
    elif motion == 1:
        vf = f"scale=1920:1080,crop=1280:720:x='(in_w-out_w)*t/{dur}':y='(in_h-out_h)/2',fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out_start}:d=0.4"
    else:
        vf = f"scale=1920:1080,crop=1280:720:x='(in_w-out_w)*(1-t/{dur})':y='(in_h-out_h)/2',fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out_start}:d=0.4"
    af = f"afade=t=in:st=0:d=0.4,afade=t=out:st={fade_out_start}:d=0.4"
    cmd = [ffmpeg, "-y", "-loop", "1", "-t", str(dur), "-i", img, "-i", aud, "-vf", vf, "-af", af, "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", "-c:a", "aac", "-shortest", out]
    subprocess.run(cmd, capture_output=True)
    return out

def ensure_music():
    if os.path.exists("bg_music.mp3") and os.path.getsize("bg_music.mp3") > 10000:
        return
    urls = [
        "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Carefree.mp3",
        "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Happy%20Boy%20Theme.mp3",
    ]
    for u in urls:
        try:
            r = requests.get(u, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200 and len(r.content) > 50000:
                open("bg_music.mp3", "wb").write(r.content)
                print("Music downloaded")
                return
        except Exception as e:
            print(f"Music download fail: {e}")
    try:
        sr = 22050
        dur = 30
        total = int(sr * dur)
        notes = [329.63, 392.0, 440.0, 392.0, 329.63, 293.66, 329.63, 261.63, 329.63, 392.0, 523.25, 440.0, 392.0, 329.63, 293.66, 261.63]
        note_dur = 0.5
        frames = bytearray()
        for i in range(total):
            t = i / sr
            idx = int(t / note_dur) % len(notes)
            freq = notes[idx]
            note_t = t % note_dur
            env = math.exp(-note_t * 2.5)
            val = (math.sin(2*math.pi*freq*t)*0.35 + math.sin(2*math.pi*freq*2*t)*0.12 + math.sin(2*math.pi*(freq/2)*t)*0.18) * env
            sample = int(max(-1, min(1, val)) * 32767 * 0.6)
            frames += struct.pack('<h', sample)
        with wave.open("bg_music.wav", "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(frames)
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run([ffmpeg, "-y", "-i", "bg_music.wav", "-c:a", "libmp3lame", "-b:a", "128k", "bg_music.mp3"], capture_output=True)
        try:
            os.remove("bg_music.wav")
        except:
            pass
        print("Music generated")
    except Exception as e:
        print(f"Music gen fail: {e}")

def analyze_ref_image(chat_id):
    try:
        bot.send_message(chat_id, "Reference image padh raha hu, style nikal raha hu...")
        prompt = "Analyze this reference image for a kids cartoon video. Give ONE line English image generation style. Include: character type and look, art style (2D cartoon etc), colors, background. Return ONLY that one line, no extra text."
        txt = None
        for name in GEMINI_MODELS:
            try:
                print(f"Trying vision model: {name}")
                m = genai.GenerativeModel(name)
                img = Image.open(REF_IMAGE_FILE)
                r = m.generate_content([prompt, img])
                if r and r.text:
                    txt = r.text
                    print(f"Vision success: {name}")
                    break
            except Exception as e:
                print(f"Vision model {name} failed: {e}")
        if txt and len(txt) > 10:
            style = txt.strip().split("\n")[0][:250] + ", same characters in every scene, 16:9"
            open(STYLE_FILE, "w").write(style)
            bot.send_message(chat_id, f"Reference image ka style save ho gaya!\n\nStyle: {style}\n\nAb /newvideo se video banao, wahi style lagega.")
        else:
            bot.send_message(chat_id, "Style nahi nikal paya. Dobara /refimage se image bhejo.")
    except Exception as e:
        print(f"Analyze fail: {e}")
        bot.send_message(chat_id, f"Image style nahi nikal paya: {e}")

def create_video(chat_id, topic, lang, style_type, ref):
    if not video_lock.acquire(blocking=False):
        bot.send_message(chat_id, "Pehli video ban rahi hai, 2-3 min wait karo. Uske baad dobara /newvideo bhejo.")
        return
    try:
        cleanup()
        ensure_music()
        bot.send_message(chat_id, "Script ban rahi hai...")
        ref_text = get_transcript(ref) if ref and ref != "skip" and "youtu" in ref else ""
        if ref_text:
            bot.send_message(chat_id, "Reference video ka style mil gaya. Usi style me bana raha hu...")
            style_suffix = get_style_from_ref(ref_text, style_type)
        elif os.path.exists(STYLE_FILE) and open(STYLE_FILE).read().strip():
            bot.send_message(chat_id, "Saved reference image style use ho raha hai...")
            style_suffix = get_style_from_ref("", style_type)
        else:
            style_suffix = CARTOON_STYLE if style_type != "Real" else REAL_STYLE
        scenes = get_script(topic, lang, ref_text, style_suffix)
        title, desc, tags = get_title_desc(topic, lang, scenes)
        bot.send_message(chat_id, f"Script ready ({len(scenes)} scenes). Video ban raha hai, 2-3 min lagega...")
        video_seed = random.randint(1, 9999)
        segs = []
        for i, sc in enumerate(scenes):
            txt = sc.get("text", "") if isinstance(sc, dict) else str(sc)
            img_prompt = sc.get("image", txt) if isinstance(sc, dict) else txt
            img = make_image(img_prompt, txt, i, style_suffix, video_seed)
            aud = make_audio(txt, lang, i)
            if not aud:
                continue
            dur = get_duration(aud)
            seg = make_segment(img, aud, i, dur)
            if os.path.exists(seg):
                segs.append(seg)
            for f in [img, aud]:
                try:
                    os.remove(f)
                except:
                    pass
            gc.collect()
        if not segs:
            bot.send_message(chat_id, "Video nahi ban paya. Dobara /newvideo try karo.")
            return
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        with open("list.txt", "w") as f:
            for s in segs:
                f.write(f"file '{s}'\n")
        subprocess.run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "final.mp4"], capture_output=True)
        for s in segs:
            try:
                os.remove(s)
            except:
                pass
        final = "final.mp4"
        if os.path.exists("bg_music.mp3"):
            subprocess.run([ffmpeg, "-y", "-i", "final.mp4", "-stream_loop", "-1", "-i", "bg_music.mp3", "-filter_complex", "[1:a]volume=0.20[a]", "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", "final_music.mp4"], capture_output=True)
            if os.path.exists("final_music.mp4"):
                final = "final_music.mp4"
        try:
            if os.path.exists(final) and os.path.getsize(final) > 18*1024*1024:
                subprocess.run([ffmpeg, "-y", "-i", final, "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", "-b:v", "800k", "-c:a", "aac", "-b:a", "96k", "final_small.mp4"], capture_output=True)
                if os.path.exists("final_small.mp4"):
                    final = "final_small.mp4"
        except Exception as e:
            print(f"Compress fail: {e}")
        bot.send_message(chat_id, f"Video ready hai!\n\nTitle: {title}\n\nDescription:\n{desc}\n\nTags: {tags}\n\nVideo bhej raha hu. Download karke YouTube par upload kar dena. Agar kuch edit karna ho to bata dena.")
        with open(final, "rb") as v:
            bot.send_video(chat_id, v, caption=f"{title}\n\nDownload karke YouTube par upload kar do.")
    except Exception as e:
        print(f"Error: {e}")
        bot.send_message(chat_id, f"Error aaya: {e}\nDobara /newvideo try karo")
    finally:
        cleanup()
        video_lock.release()

@bot.message_handler(commands=["start"])
def start(m):
    bot.reply_to(m, "Namaste! Mai tumhara Video Bot hu.\nVideo banane ke liye /newvideo bhejo.\nPehle /refimage se sample image bhejo to wahi cartoon style lagega.\nMusic bot khud lagayega, tumhe kuch nahi bhejna.\nVideo yahin Telegram me milegi, tum YouTube par khud upload karna.\nVoice badalne ke liye /changevoice")

@bot.message_handler(commands=["newvideo"])
def newvideo(m):
    state[m.chat.id] = {"step": "topic"}
    bot.reply_to(m, "Topic bhejo. Example: Ek chota khargosh aur kachhua ki kahani")

@bot.message_handler(commands=["refimage"])
def refimage(m):
    state[m.chat.id] = {"step": "refimage"}
    bot.reply_to(m, "Ab apni 1 sample cartoon image bhejo. Character saaf dikhna chahiye. Image bhejte hi style save ho jayega.")

@bot.message_handler(commands=["changevoice"])
def changevoice(m):
    global voice
    idx = (VOICES.index(voice) + 1) % len(VOICES)
voice = VOICES[idx]
try:
    json.dump({"voice": voice}, open("voice_config.json", "w"))
except:
    pass
bot.reply_to(m, f"Voice badal gayi: {voice}")
@bot.message_handler(content_types=["photo"])
def handle_photo(m):
if m.chat.id in state and state[m.chat.id].get("step") == "refimage":
try:
f = bot.get_file(m.photo[-1].file_id)
bot.download_file(f.file_path, REF_IMAGE_FILE)
state.pop(m.chat.id, None)
bot.reply_to(m, "Image mil gayi! Style nikal raha hu...")
threading.Thread(target=analyze_ref_image, args=(m.chat.id,)).start()
except Exception as e:
bot.reply_to(m, f"Image save nahi hui: {e}")

@bot.message_handler(func=lambda m: True)
def handle(m):
cid = m.chat.id
if cid not in state:
return
s = state[cid]
if s.get("step") == "refimage":
bot.reply_to(m, "Image bhejo, text nahi. /refimage ke baad photo bhejo.")
return
txt = m.text.strip()
if s["step"] == "topic":
s["topic"] = txt; s["step"] = "lang"
bot.reply_to(m, "Language bhejo: Hindi, English, ya Hinglish")
elif s["step"] == "lang":
s["lang"] = txt; s["step"] = "style"
bot.reply_to(m, "Video Style bhejo: Cartoon ya Real. Cartoon kids ke liye best hai.")
elif s["step"] == "style":
s["style"] = txt; s["step"] = "ref"
bot.reply_to(m, "Reference YouTube link bhejo (usi style me banegi), ya 'skip' likho")
elif s["step"] == "ref":
topic, lang, style_type, ref = s["topic"], s["lang"], s["style"], txt
state.pop(cid, None)
threading.Thread(target=create_video, args=(cid, topic, lang, style_type, ref)).start()

@app.route("/")
def home():
return "Bot Live"

def polling():
while True:
try:
bot.infinity_polling(timeout=20)
except Exception as e:
print(f"Polling error: {e}")
time.sleep(5)

if name == "main":
threading.Thread(target=polling, daemon=True).start()
port = int(os.environ.get("PORT", 10000))
app.run(host="0.0.0.0", port=port)
