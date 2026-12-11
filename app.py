import os, json, re, asyncio, subprocess, threading, random, requests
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
from datetime import datetime, timedelta, timezone

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except:
    FFMPEG = "ffmpeg"

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")
YT_ID = os.getenv("YT_CLIENT_ID")
YT_SECRET = os.getenv("YT_CLIENT_SECRET")
YT_REFRESH = os.getenv("YT_REFRESH_TOKEN")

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
    return _orig_model(AUTO_MODEL or name, *a, **k
                       from google.generativeai.generative_models import GenerativeModel as _RealModel

FALLBACK_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-1.5-flash",
    "gemini-1.5-flash-8b",
]

class SmartModel:
    def __init__(self, *args, **kwargs):
        pass
    def generate_content(self, prompt, *args, **kwargs):
        last_err = None
        for name in FALLBACK_MODELS:
            try:
                return _RealModel(name).generate_content(prompt, *args, **kwargs)
            except Exception as e:
                last_err = e
                print("Model failed:", name, str(e)[:120])
        raise last_err

genai.GenerativeModel = SmartModel
bot = telebot.TeleBot(BOT_TOKEN)
user_data = {}
VOICE_FILE = "voice_config.json"

def get_voice():
    if os.path.exists(VOICE_FILE):
        return json.load(open(VOICE_FILE)).get("voice", "hi-IN-SwaraNeural")
    return "hi-IN-SwaraNeural"

def save_voice(v):
    json.dump({"voice": v}, open(VOICE_FILE, "w"))

def get_duration(path):
    try:
        r = subprocess.run([FFMPEG, "-i", path], capture_output=True, text=True)
        m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
        if m:
            h, mi, s = map(float, m.groups())
            return h*3600+mi*60+s
    except:
        pass
    return 5.0

def download_image(prompt, out):
    url = f"https://image.pollinations.ai/prompt/{requests.utils.quote(prompt)}?width=1280&height=720&seed={random.randint(1,99999)}&nologo=true"
    try:
        r = requests.get(url, timeout=30, headers={"User-Agent":"Mozilla/5.0"})
        open(out, "wb").write(r.content)
    except:
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (1280,720), (30,30,60))
        d = ImageDraw.Draw(img)
        d.text((50,350), prompt[:40], fill=(255,255,255))
        img.save(out)

async def tts(text, voice, out):
    try:
        await edge_tts.Communicate(text, voice).save(out)
    except:
        lang = 'hi' if 'hi-IN' in voice else 'en'
        gTTS(text=text, lang=lang).save(out)

def generate_script(topic, language, niche, ref_text=None, use_ref=False):
    model = genai.GenerativeModel("gemini-2.5-flas h")
    lang_rule = {"hindi":"Write in Hindi (Devanagari script)","english":"Write in English","hinglish":"Write in Hinglish (Roman Hindi)","both":"Write in Hindi, simple words"}.get(language,"Write in Hindi")
    prompt = f"""You are a YouTube Shorts writer. Topic: {topic}. Niche: {niche}. {lang_rule}.
Make 8 to 10 scenes. First scene must be a strong hook. Each scene text 8-12 words only.
Return ONLY JSON array like: [{{"text":"...","image_prompt":"..."}}, ...]
image_prompt should be in English, detailed, cartoon style for kids, cinematic for others.
Do not add any extra text."""
    if use_ref and ref_text:
        prompt += f"\nReference transcript: {ref_text[:2000]}\nRewrite it in your own words, do not copy."
    resp = model.generate_content(prompt)
    txt = re.sub(r"```json|```", "", resp.text).strip()
    return json.loads(txt)

def get_transcript(url):
    try:
        vid = re.search(r"(?:v=|youtu\.be/)([a-zA-Z0-9_-]{11})", url).group(1)
        t = YouTubeTranscriptApi.get_transcript(vid, languages=['hi','en'])
        return " ".join([x['text'] for x in t])
    except:
        return None

def create_video(scenes, voice, chat_id):
    os.makedirs("work", exist_ok=True)
    segments = []
    for i, sc in enumerate(scenes):
        img = f"work/s{i}.jpg"
        aud = f"work/s{i}.mp3"
        seg = f"work/seg{i}.mp4"
        download_image(sc["image_prompt"], img)
        asyncio.run(tts(sc["text"], voice, aud))
        dur = get_duration(aud)
        frames = max(30, int(dur*30))
        cmd = [FFMPEG,"-y","-i",img,"-i",aud,"-vf",f"scale=1280:720,zoompan=z='1+0.08*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=30","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-shortest",seg]
        subprocess.run(cmd, capture_output=True)
        segments.append(seg)
    with open("work/list.txt","w") as f:
        for s in segments: f.write(f"file '{s}'\n")
    subprocess.run([FFMPEG,"-y","-f","concat","-safe","0","-i","work/list.txt","-c","copy","work/temp.mp4"], capture_output=True)
    if os.path.exists("bg_music.mp3"):
        cmd = [FFMPEG,"-y","-i","work/temp.mp4","-stream_loop","-1","-i","bg_music.mp3","-filter_complex","[0:a]volume=1.0[a0];[1:a]volume=0.12[a1];[a0][a1]amix=inputs=2:duration=first[a]","-map","0:v","-map","[a]","-c:v","copy","-c:a","aac","work/final.mp4"]
        subprocess.run(cmd, capture_output=True)
    else:
        subprocess.run([FFMPEG,"-y","-i","work/temp.mp4","-c","copy","work/final.mp4"], capture_output=True)
    return "work/final.mp4"

def upload_yt(path, title, desc, tags, publish_at=None):
    creds = Credentials(token=None, refresh_token=YT_REFRESH, client_id=YT_ID, client_secret=YT_SECRET, token_uri="https://oauth2.googleapis.com/token")
    yt = build("youtube","v3", credentials=creds)
    body = {"snippet":{"title":title[:100],"description":desc,"tags":tags,"categoryId":"22"},"status":{"privacyStatus":"private" if publish_at else "public","selfDeclaredMadeForKids":False}}
    if publish_at: body["status"]["publishAt"] = publish_at
    req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
    res = req.execute()
    return res["id"]

def process_video(chat_id):
    d = user_data[chat_id]
    try:
        bot.send_message(chat_id, "Video ban raha hai... Script ban rahi hai")
        ref_text = get_transcript(d["ref"]) if d.get("ref") and d["ref"]!="skip" else None
        scenes = generate_script(d["topic"], d["language"], d.get("niche","general"), ref_text, d.get("use_ref",False))
        bot.send_message(chat_id, f"Script ready ({len(scenes)} scenes). Voice aur video ban raha hai, 2-3 min lagega...")
        voice = get_voice()
        video_path = create_video(scenes, voice, chat_id)
        model = genai.GenerativeModel("gemini-3.5-flash-lite")
        meta = model.generate_content(f"Topic: {d['topic']}. Give YouTube title, 2 line description with hashtags, and 5 tags. Return JSON: {{\"title\":\"...\",\"desc\":\"...\",\"tags\":[...]}}").text
        meta = json.loads(re.sub(r"```json|```","",meta).strip())
        publish_at = None
        if d["schedule"] != "now":
            dt = datetime.strptime(d["schedule"], "%Y-%m-%d %H:%M")
            dt_utc = dt - timedelta(hours=5, minutes=30)
            publish_at = dt_utc.replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        vid_id = upload_yt(video_path, meta["title"], meta["desc"], meta["tags"], publish_at)
        bot.send_message(chat_id, f"Ho gaya! Video ready hai:\nhttps://youtu.be/{vid_id}\nSchedule: {d['schedule']}")
    except Exception as e:
        bot.send_message(chat_id, f"Error aaya: {e}\nDobara /newvideo try karo")

@bot.message_handler(commands=['start'])
def start(m):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add("/newvideo", "/changevoice", "/music")
    bot.send_message(m.chat.id, "Namaste! Mai tumhara Video Bot hu.\n/newvideo - Naya video banao\n/changevoice - Voice badlo\n/music - Background music badlo", reply_markup=kb)

@bot.message_handler(commands=['changevoice'])
def ch_voice(m):
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("Hindi Ladki", callback_data="v:hi-IN-SwaraNeural"))
    kb.add(types.InlineKeyboardButton("Hindi Ladka", callback_data="v:hi-IN-MadhurNeural"))
    kb.add(types.InlineKeyboardButton("English Ladki", callback_data="v:en-US-AriaNeural"))
    kb.add(types.InlineKeyboardButton("English Ladka", callback_data="v:en-US-GuyNeural"))
    bot.send_message(m.chat.id, "Voice choose karo:", reply_markup=kb)

@bot.message_handler(commands=['music'])
def ch_music(m):
    bot.send_message(m.chat.id, "Ab background music ki audio file bhejo. Bot use save kar lega.")
    bot.register_next_step_handler(m, save_music)

def save_music(m):
    if m.content_type in ['audio','document']:
        f = bot.get_file(m.audio.file_id if m.content_type=='audio' else m.document.file_id)
        open("bg_music.mp3","wb").write(bot.download_file(f.file_path))
        bot.send_message(m.chat.id, "Music save ho gaya. Ab har video me yahi lagega.")
    else:
        bot.send_message(m.chat.id, "Audio file bhejo")

@bot.message_handler(commands=['newvideo'])
def new_video(m):
    user_data[m.chat.id] = {}
    bot.send_message(m.chat.id, "Topic bhejo. Example: Ek chota khargosh aur kachhua ki kahani")
    bot.register_next_step_handler(m, get_topic)

def get_topic(m):
    user_data[m.chat.id]["topic"] = m.text
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("Hindi", callback_data="lang:hindi"))
    kb.add(types.InlineKeyboardButton("English", callback_data="lang:english"))
    kb.add(types.InlineKeyboardButton("Hinglish", callback_data="lang:hinglish"))
    kb.add(types.InlineKeyboardButton("Both", callback_data="lang:both"))
    bot.send_message(m.chat.id, "Language choose karo:", reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data.startswith("lang:"))
def lang_cb(c):
    user_data[c.message.chat.id]["language"] = c.data.split(":")[1]
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("Image + Motion", callback_data="med:image"))
    kb.add(types.InlineKeyboardButton("Video Style", callback_data="med:video"))
    kb.add(types.InlineKeyboardButton("Dono", callback_data="med:both"))
    bot.edit_message_text("Video/Image choose karo:", c.message.chat.id, c.message.message_id, reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data.startswith("med:"))
def med_cb(c):
    user_data[c.message.chat.id]["media"] = c.data.split(":")[1]
    bot.send_message(c.message.chat.id, "Reference video link hai? Nahi hai to 'skip' likh do")
    bot.register_next_step_handler(c.message, get_ref)

def get_ref(m):
    user_data[m.chat.id]["ref"] = m.text.strip()
    ref_text = get_transcript(m.text) if m.text!="skip" else None
    if ref_text:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("Reference script use karo", callback_data="use:yes"))
        kb.add(types.InlineKeyboardButton("Nayi script banao", callback_data="use:no"))
        bot.send_message(m.chat.id, "Reference mil gaya. Script ka kya karu?", reply_markup=kb)
    else:
        bot.send_message(m.chat.id, "Schedule time bhejo. Format: 2025-12-10 08:00\nYa abhi dalna hai to 'now' likh do")
        bot.register_next_step_handler(m, get_schedule)

@bot.callback_query_handler(func=lambda c: c.data.startswith("use:"))
def use_cb(c):
    user_data[c.message.chat.id]["use_ref"] = (c.data=="use:yes")
    bot.send_message(c.message.chat.id, "Schedule time bhejo. Format: 2025-12-10 08:00\nYa 'now' likh do")
    bot.register_next_step_handler(c.message, get_schedule)

def get_schedule(m):
    user_data[m.chat.id]["schedule"] = m.text.strip()
    bot.send_message(m.chat.id, "Samajh gaya. Video banana shuru kar raha hu...")
    threading.Thread(target=process_video, args=(m.chat.id,)).start()

@bot.callback_query_handler(func=lambda c: c.data.startswith("v:"))
def voice_cb(c):
    save_voice(c.data.split(":")[1])
    bot.answer_callback_query(c.id, "Voice save ho gayi")

if not os.path.exists("bg_music.mp3"):
    try:
        r = requests.get("https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3", timeout=20)
        open("bg_music.mp3","wb").write(r.content)
    except: pass

def run_bot():
    try:
        bot.polling(none_stop=True, interval=0)
    except Exception as e:
        print("Bot error:", e)

threading.Thread(target=run_bot, daemon=True).start()

app = Flask(__name__)
@app.route('/')
def home(): return "Bot Live 24/7"

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
