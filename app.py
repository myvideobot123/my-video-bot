import os, json, threading, time, asyncio, subprocess, re, random, requests, gc
import telebot
import google.generativeai as genai
from flask import Flask
from PIL import Image, ImageDraw
import imageio_ffmpeg

BOT_TOKEN = os.environ.get("BOT_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID")
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET")
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN")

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

def cleanup():
    for f in os.listdir("."):
        if f.startswith(("scene_", "audio_", "seg_")) or f in ["final.mp4", "final_music.mp4", "list.txt"]:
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

def fallback_script(topic, lang):
    if lang == "English":
        return [f"This is the story of {topic}.", "Once upon a time, a small rabbit lived in a forest.", "One day he met a slow tortoise.", "The rabbit laughed and said, I am very fast.", "The tortoise said, let us have a race.", "The race started and rabbit ran very fast.", "Rabbit slept under a tree thinking he will win.", "Tortoise walked slowly but never stopped."]
    return [f"Ye kahani hai {topic} ki.", "Ek samay ki baat hai, ek chota khargosh jungle me rehta tha.", "Ek din uski mulakat ek kachhue se hui.", "Khargosh hasa aur bola, mai bahut tez hu.", "Kachhua bola, chalo daud lagate hai.", "Daud shuru hui, khargosh bahut tez bhaga.", "Khargosh ped ke neeche so gaya, socha jeet pakki hai.", "Kachhua dheere dheere chalta raha, ruka nahi."]

def get_script(topic, lang, ref_text):
    prompt = f"""Topic: {topic}
Language: {lang}
Reference style (if any): {ref_text[:500] if ref_text else 'none'}
Make 8 scenes for a YouTube video. First scene must be a strong hook. Each scene 8-12 words only. Return ONLY a JSON array of strings. Example: ["scene1", "scene2"]"""
    txt = ask_gemini(prompt)
    if not txt:
        return fallback_script(topic, lang)
    try:
        txt = txt.strip().replace("```json", "").replace("```", "")
        data = json.loads(txt)
        if isinstance(data, list) and len(data) >= 3:
            return data[:8]
    except:
        pass
    lines = [l.strip("-• ") for l in txt.split("\n") if l.strip()]
    return lines[:8] if len(lines) >= 3 else fallback_script(topic, lang)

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
        vid = url.split("v=")[-1].split("&")[0].split("/")[-1]
        t = YouTubeTranscriptApi.get_transcript(vid)
        return " ".join([x["text"] for x in t])[:1000]
    except:
        return ""

def make_image(text, idx):
    fname = f"scene_{idx}.jpg"
    try:
        q = requests.utils.quote(text + ", kids story book illustration, colorful, 16:9")
        url = f"https://image.pollinations.ai/prompt/{q}?width=1280&height=720&nologo=true&seed={random.randint(1,9999)}"
        r = requests.get(url, timeout=30)
        if r.status_code == 200 and len(r.content) > 5000:
            open(fname, "wb").write(r.content)
            try:
                im = Image.open(fname)
                im = im.convert("RGB")
                im = im.resize((1280, 720))
                im.save(fname, quality=85)
            except:
                pass
            return fname
    except Exception as e:
        print(f"Image fail: {e}")
    img = Image.new("RGB", (1280, 720), (random.randint(50,150), random.randint(50,150), random.randint(50,150)))
    d = ImageDraw.Draw(img)
    d.text((50, 330), text[:40], fill=(255,255,255))
    img.save(fname)
    return fname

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
            return fname
    except Exception as e:
        print(f"EdgeTTS fail: {e}")
    try:
        from gtts import gTTS
        gl = "en" if lang == "English" else "hi"
        gTTS(text=text, lang=gl).save(fname)
        return fname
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

def make_segment(img, aud, idx):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    dur = get_duration(aud)
    out = f"seg_{idx}.mp4"
    cmd = [ffmpeg, "-y", "-loop", "1", "-t", str(dur), "-i", img, "-i", aud,
           "-vf", "scale=1280:720,zoompan=z='min(zoom+0.0015,1.5)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720:fps=30",
           "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", "-c:a", "aac", "-shortest", out]
    subprocess.run(cmd, capture_output=True)
    return out

def upload_youtube(video_path, title, desc, tags, schedule):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    creds = Credentials(token=None, refresh_token=YT_REFRESH_TOKEN, token_uri="https://oauth2.googleapis.com/token", client_id=YT_CLIENT_ID, client_secret=YT_CLIENT_SECRET, scopes=["https://www.googleapis.com/auth/youtube.upload"])
    youtube = build("youtube", "v3", credentials=creds)
    body = {"snippet": {"title": title[:100], "description": desc[:5000], "tags": [tags], "categoryId": "22"}, "status": {"privacyStatus": "private" if schedule != "now" else "public", "selfDeclaredMadeForKids": "yes"}}
    if schedule != "now":
        try:
            from datetime import datetime, timedelta
            dt = datetime.strptime(schedule, "%Y-%m-%d %H:%M")
            dt_utc = dt - timedelta(hours=5, minutes=30)
            body["status"]["publishAt"] = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        except:
            body["status"]["privacyStatus"] = "public"
    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
    return resp["id"]

def create_video(chat_id, topic, lang, ref, schedule):
    if not video_lock.acquire(blocking=False):
        bot.send_message(chat_id, "Pehli video ban rahi hai, 2-3 min wait karo. Uske baad dobara /newvideo bhejo.")
        return
    try:
        cleanup()
        bot.send_message(chat_id, "Script ban rahi hai...")
        ref_text = get_transcript(ref) if ref and ref != "skip" and "youtube" in ref else ""
        scenes = get_script(topic, lang, ref_text)
        title, desc, tags = get_title_desc(topic, lang, scenes)
        bot.send_message(chat_id, f"Script ready ({len(scenes)} scenes). Video ban raha hai, 2-3 min lagega...")
        segs = []
        for i, s in enumerate(scenes):
            img = make_image(s, i)
            aud = make_audio(s, lang, i)
            if not aud:
                continue
            seg = make_segment(img, aud, i)
            if os.path.exists(seg):
                segs.append(seg)
            try:
                os.remove(img)
            except:
                pass
            try:
                os.remove(aud)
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
            subprocess.run([ffmpeg, "-y", "-i", "final.mp4", "-i", "bg_music.mp3", "-filter_complex", "[1:a]volume=0.12[a]", "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", "final_music.mp4"], capture_output=True)
            if os.path.exists("final_music.mp4"):
                final = "final_music.mp4"
        vid_id = upload_youtube(final, title, desc, tags, schedule)
        bot.send_message(chat_id, f"Ho gaya! Video link: https://youtu.be/{vid_id}\nTitle: {title}")
    except Exception as e:
        print(f"Error: {e}")
        bot.send_message(chat_id, f"Error aaya: {e}\nDobara /newvideo try karo")
    finally:
        cleanup()
        video_lock.release()

@bot.message_handler(commands=["start"])
def start(m):
    bot.reply_to(m, "Namaste! Mai tumhara Video Bot hu.\nVideo banane ke liye /newvideo bhejo.\nVoice badalne ke liye /changevoice\nMusic ke liye /music")

@bot.message_handler(commands=["newvideo"])
def newvideo(m):
    state[m.chat.id] = {"step": "topic"}
    bot.reply_to(m, "Topic bhejo. Example: Ek chota khargosh aur kachhua ki kahani")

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

@bot.message_handler(commands=["music"])
def music(m):
    state[m.chat.id] = {"step": "music"}
    bot.reply_to(m, "Ab background music ka audio file bhejo.")

@bot.message_handler(content_types=["audio", "document"])
def handle_file(m):
    if m.chat.id in state and state[m.chat.id].get("step") == "music":
        try:
            f = bot.get_file(m.audio.file_id) if m.content_type == "audio" else bot.get_file(m.document.file_id)
            bot.download_file(f.file_path, "bg_music.mp3")
            bot.reply_to(m, "Music save ho gaya. Ab har video me lagega.")
        except Exception as e:
            bot.reply_to(m, f"Music save nahi hua: {e}")
        state.pop(m.chat.id, None)

@bot.message_handler(func=lambda m: True)
def handle(m):
    cid = m.chat.id
    if cid not in state:
        return
    s = state[cid]
    txt = m.text.strip()
    if s["step"] == "topic":
        s["topic"] = txt; s["step"] = "lang"
        bot.reply_to(m, "Language bhejo: Hindi, English, ya Hinglish")
    elif s["step"] == "lang":
        s["lang"] = txt; s["step"] = "media"
        bot.reply_to(m, "Media bhejo: Image + Motion")
    elif s["step"] == "media":
        s["media"] = txt; s["step"] = "ref"
        bot.reply_to(m, "Reference YouTube link bhejo, ya 'skip' likho")
    elif s["step"] == "ref":
        s["ref"] = txt; s["step"] = "schedule"
        bot.reply_to(m, "Schedule bhejo: 'now' ya date time jaise 2026-12-11 23:00")
    elif s["step"] == "schedule":
        topic, lang, ref = s["topic"], s["lang"], s["ref"]
        state.pop(cid, None)
        threading.Thread(target=create_video, args=(cid, topic, lang, ref, txt)).start()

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

if __name__ == "__main__":
    threading.Thread(target=polling, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
