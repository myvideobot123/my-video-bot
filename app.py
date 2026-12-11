import os, json, re, asyncio, subprocess, threading, random, time
from datetime import datetime, timedelta, timezone
import requests
import telebot
from telebot import types
import google.generativeai as genai
import edge_tts
from gtts import gTTS
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from youtube_transcript_api import YouTubeTranscriptApi
from flask import Flask

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = "ffmpeg"

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")
YT_ID = os.getenv("YT_CLIENT_ID")
YT_SECRET = os.getenv("YT_CLIENT_SECRET")
YT_REFRESH = os.getenv("YT_REFRESH_TOKEN")
MUSIC_URL = "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3"

genai.configure(api_key=GEMINI_KEY)

_orig_model = genai.GenerativeModel
def _pick_model():
    try:
        names = []
        for m in genai.list_models():
            n = m.name
            if "generateContent" in m.supported_generation_methods and "gemini" in n and "flash" in n and "lite" not in n:
                names.append(n)
        names.sort(reverse=True)
        names.sort(key=lambda n: ("exp" in n or "preview" in n))
        return names[0] if names else None
    except Exception as e:
        print("Model list error:", e)
        return None
AUTO_MODEL = _pick_model()
print("Using model:", AUTO_MODEL)

def _smart_model(name=None, *a, **k):
    return _orig_model(AUTO_MODEL or name, *a, **k)
genai.GenerativeModel = _smart_model
bot = telebot.TeleBot(BOT_TOKEN)
user_data = {}
VOICE_FILE = "voice_config.json"
DEFAULT_VOICE = "hi-IN-SwaraNeural"
MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-flash-8b"]

# ---------- AI ----------
def ask_ai(prompt):
    last = None
    for name in MODELS:
        try:
            return genai.GenerativeModel(name).generate_content(prompt).text
        except Exception as e:
            last = e
            print("Model failed:", name, str(e)[:150])
    raise last

def clean_json(txt):
    txt = re.sub(r"```json|```", "", txt).strip()
    return json.loads(txt)

def make_script(topic, language, ref_text=None):
    lang_rule = {"hindi": "Hindi (Devanagari script)", "english": "English",
                 "hinglish": "Hinglish (Roman Hindi)", "both": "simple Hindi"}.get(language, "Hindi")
    prompt = (f"You are a YouTube Shorts writer. Topic: {topic}. Write narration in {lang_rule}. "
              "Make 8 to 10 scenes. First scene must be a strong hook. Each scene text 8-12 words only. "
              'Return ONLY a JSON array like [{"text":"...","image_prompt":"..."}]. '
              "image_prompt must be in English, detailed, cartoon style for kids, cinematic for others. No extra text.")
    if ref_text:
        prompt += "\nReference transcript (rewrite in your own words, do not copy):\n" + ref_text[:2000]
    data = clean_json(ask_ai(prompt))
    if isinstance(data, dict):
        data = data.get("scenes", [])
    return data

def make_meta(topic):
    prompt = (f'Topic: {topic}. Give a YouTube title (max 60 chars), a 2 line description with hashtags, '
              'and 5 tags. Return ONLY JSON: {"title":"...","desc":"...","tags":["..."]}')
    return clean_json(ask_ai(prompt))

def get_transcript(url):
    try:
        vid = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url).group(1)
        items = YouTubeTranscriptApi.get_transcript(vid, languages=["hi", "en"])
        return " ".join(x["text"] for x in items)
    except Exception:
        return None

# ---------- Voice / Image / Video ----------
def get_voice():
    try:
        return json.load(open(VOICE_FILE)).get("voice", DEFAULT_VOICE)
    except Exception:
        return DEFAULT_VOICE

def save_voice(v):
    json.dump({"voice": v}, open(VOICE_FILE, "w"))

async def _edge_save(text, voice, out):
    await edge_tts.Communicate(text, voice).save(out)

def make_voice(text, voice, out):
    try:
        asyncio.run(_edge_save(text, voice, out))
    except Exception as e:
        print("edge-tts failed, using gTTS:", str(e)[:120])
        lang = "hi" if voice.startswith("hi") else "en"
        gTTS(text=text, lang=lang).save(out)

def get_duration(path):
    r = subprocess.run([FFMPEG, "-i", path], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    if m:
        h, mi, s = m.groups()
        return int(h) * 3600 + int(mi) * 60 + float(s)
    return 5.0

def download_image(prompt, out):
    url = ("https://image.pollinations.ai/prompt/" + requests.utils.quote(prompt)
           + f"?width=1280&height=720&seed={random.randint(1, 99999)}&nologo=true")
    try:
        r = requests.get(url, timeout=60)
        if r.status_code != 200 or len(r.content) < 1000:
            raise Exception("bad image response")
        open(out, "wb").write(r.content)
    except Exception:
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (1280, 720), (30, 30, 60))
        ImageDraw.Draw(img).text((50, 350), prompt[:60], fill=(255, 255, 255))
        img.save(out)

def create_video(scenes, voice):
    os.makedirs("work", exist_ok=True)
    segs = []
    for i, sc in enumerate(scenes):
        img, aud, seg = f"work/s{i}.jpg", f"work/s{i}.mp3", f"work/seg{i}.mp4"
        download_image(sc["image_prompt"], img)
        make_voice(sc["text"], voice, aud)
        dur = get_duration(aud)
        frames = max(30, int(dur * 30))
        vf = (f"scale=1280:720,zoompan=z='1+0.08*on/{frames}':x='iw/2-(iw/zoom/2)':"
              f"y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=30")
        subprocess.run([FFMPEG, "-y", "-i", img, "-i", aud, "-vf", vf,
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", seg],
                       capture_output=True)
        segs.append(seg)

    with open("work/list.txt", "w") as f:
        for s in segs:
            f.write(f"file '{os.path.abspath(s)}'\n")
    subprocess.run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", "work/list.txt",
                    "-c", "copy", "work/temp.mp4"], capture_output=True)

    res = None
    if os.path.exists("bg_music.mp3"):
        res = subprocess.run([FFMPEG, "-y", "-i", "work/temp.mp4", "-stream_loop", "-1", "-i", "bg_music.mp3",
                              "-filter_complex", "[0:a]volume=1.0[a0];[1:a]volume=0.12[a1];[a0][a1]amix=inputs=2:duration=first[a]",
                              "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", "work/final.mp4"],
                             capture_output=True)
    if res is None or res.returncode != 0:
        subprocess.run([FFMPEG, "-y", "-i", "work/temp.mp4", "-c", "copy", "work/final.mp4"], capture_output=True)
    return "work/final.mp4"

# ---------- YouTube ----------
def upload_yt(path, title, desc, tags, publish_at=None):
    creds = Credentials(token=None, refresh_token=YT_REFRESH, client_id=YT_ID,
                        client_secret=YT_SECRET, token_uri="https://oauth2.googleapis.com/token")
    yt = build("youtube", "v3", credentials=creds)
    body = {"snippet": {"title": title[:100], "description": desc, "tags": tags, "categoryId": "22"},
            "status": {"privacyStatus": "private" if publish_at else "public", "selfDeclaredMadeForKids": False}}
    if publish_at:
        body["status"]["publishAt"] = publish_at
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
    return req.execute()["id"]

# ---------- Pipeline ----------
def process_video(uid):
    d = user_data.get(uid, {})
    try:
        bot.send_message(uid, "Script ban rahi hai...")
        ref = d.get("ref")
        ref_text = get_transcript(ref) if ref and ref != "skip" else None
        scenes = make_script(d["topic"], d.get("language", "hindi"), ref_text)
        bot.send_message(uid, f"Script ready ({len(scenes)} scenes). Video ban raha hai, 2-3 min lagega...")
        video = create_video(scenes, get_voice())
        meta = make_meta(d["topic"])
        publish_at = None
        sched = d.get("schedule", "now")
        if sched != "now":
            dt = datetime.strptime(sched, "%Y-%m-%d %H:%M")
            dt_utc = (dt - timedelta(hours=5, minutes=30)).replace(tzinfo=timezone.utc)
            publish_at = dt_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        vid = upload_yt(video, meta["title"], meta["desc"], meta["tags"], publish_at)
        bot.send_message(uid, f"Ho gaya! Video link:\nhttps://youtu.be/{vid}\nSchedule: {sched}")
    except Exception as e:
        bot.send_message(uid, f"Error aaya: {str(e)[:500]}\nDobara /newvideo try karo")

# ---------- Telegram handlers ----------
@bot.message_handler(commands=["start"])
def start(m):
    bot.send_message(m.chat.id, "Namaste! Mai tumhara Video Bot hu.\n/newvideo - Naya video banao\n/changevoice - Voice badlo\n/music - Background music badlo")

@bot.message_handler(commands=["changevoice"])
def ch_voice(m):
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("Hindi Ladki", callback_data="v:hi-IN-SwaraNeural"))
    kb.add(types.InlineKeyboardButton("Hindi Ladka", callback_data="v:hi-IN-MadhurNeural"))
    kb.add(types.InlineKeyboardButton("English Ladki", callback_data="v:en-US-AriaNeural"))
    kb.add(types.InlineKeyboardButton("English Ladka", callback_data="v:en-US-GuyNeural"))
    bot.send_message(m.chat.id, "Voice choose karo:", reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data.startswith("v:"))
def voice_cb(c):
    save_voice(c.data.split(":", 1)[1])
    bot.answer_callback_query(c.id, "Voice save ho gayi")

@bot.message_handler(commands=["music"])
def ch_music(m):
    bot.send_message(m.chat.id, "Ab background music ki audio file bhejo.")
    bot.register_next_step_handler(m, save_music)

def save_music(m):
    fid = m.audio.file_id if m.audio else (m.document.file_id if m.document else None)
    if not fid:
        bot.send_message(m.chat.id, "Audio file bhejo")
        return
    f = bot.get_file(fid)
    open("bg_music.mp3", "wb").write(bot.download_file(f.file_path))
    bot.send_message(m.chat.id, "Music save ho gaya. Ab har video me yahi lagega.")

@bot.message_handler(commands=["newvideo"])
def new_video(m):
    user_data[m.chat.id] = {}
    bot.send_message(m.chat.id, "Topic bhejo. Example: Ek chota khargosh aur kachhua ki kahani")
    bot.register_next_step_handler(m, get_topic)

def get_topic(m):
    user_data.setdefault(m.chat.id, {})["topic"] = m.text.strip()
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("Hindi", callback_data="lang:hindi"))
    kb.add(types.InlineKeyboardButton("English", callback_data="lang:english"))
    kb.add(types.InlineKeyboardButton("Hinglish", callback_data="lang:hinglish"))
    kb.add(types.InlineKeyboardButton("Both", callback_data="lang:both"))
    bot.send_message(m.chat.id, "Language choose karo:", reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data.startswith("lang:"))
def lang_cb(c):
    user_data.setdefault(c.message.chat.id, {})["language"] = c.data.split(":", 1)[1]
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("Image + Motion", callback_data="med:image"))
    kb.add(types.InlineKeyboardButton("Video Style", callback_data="med:video"))
    kb.add(types.InlineKeyboardButton("Dono", callback_data="med:both"))
    bot.edit_message_text("Video/Image choose karo:", c.message.chat.id, c.message.message_id, reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data.startswith("med:"))
def med_cb(c):
    user_data.setdefault(c.message.chat.id, {})["media"] = c.data.split(":", 1)[1]
    bot.send_message(c.message.chat.id, "Reference YouTube link bhejo. Nahi hai to 'skip' likh do")
    bot.register_next_step_handler(c.message, get_ref)

def get_ref(m):
    user_data.setdefault(m.chat.id, {})["ref"] = m.text.strip()
    bot.send_message(m.chat.id, "Schedule bhejo. Format: 2026-12-11 23:00 (IST)\nAbhi ke liye sirf 'now' likho")
    bot.register_next_step_handler(m, get_schedule)

def get_schedule(m):
    text = m.text.strip()
    if text != "now":
        try:
            datetime.strptime(text, "%Y-%m-%d %H:%M")
        except ValueError:
            bot.send_message(m.chat.id, "Format galat hai. Example: 2026-12-11 23:00 ya 'now'")
            bot.register_next_step_handler(m, get_schedule)
            return
    user_data.setdefault(m.chat.id, {})["schedule"] = text
    bot.send_message(m.chat.id, "Samajh gaya. Video banana shuru kar raha hu...")
    threading.Thread(target=process_video, args=(m.chat.id,), daemon=True).start()

# ---------- Start ----------
def run_bot():
    while True:
        try:
            bot.polling(none_stop=True, interval=0, timeout=30)
        except Exception as e:
            print("Polling error:", e)
            time.sleep(5)

def fetch_music():
    if not os.path.exists("bg_music.mp3"):
        try:
            open("bg_music.mp3", "wb").write(requests.get(MUSIC_URL, timeout=20).content)
        except Exception:
            pass

if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    threading.Thread(target=fetch_music, daemon=True).start()
    app = Flask(__name__)

    @app.route("/")
    def home():
        return "Bot Live 24/7"

    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
