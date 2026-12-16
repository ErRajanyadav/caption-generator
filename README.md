# Caption Generator

Sample videos se caption style seekho, phir kisi bhi video par usi style me
automatic captions lagao.

## Kaise kaam karta hai

1. **Step 1, Sample videos (maximum 50):** Jin videos jaisa caption style
   chahiye, wo upload karo. App har sample ke frames dekh kar style ka
   estimate lagata hai:
   - caption ki position (upar se kitne percent)
   - text colour aur highlight colour
   - font size (video height ke percent me)
   - background box hai ya nahi
   - animation ka andaza (pop / fade / word highlight / none)
   Phir sabse milta-julta built-in preset chunta hai aur learned values
   us par laga deta hai. Zyada samples = better estimate.
2. **Step 2, Style edit + preview:** Preset badlo ya colour, size,
   position, animation, words-per-caption khud set karo. Preview image
   dekh kar confirm karo.
3. **Step 3, Apna video:** Video upload karo. Speech local Whisper se
   transcribe hoti hai (word-by-word timing ke saath), captions chune hue
   style me video par burn ho jate hain.
   Download: **captioned MP4 + SRT + ASS + transcript TXT**.

## Presets

Gallery me Raj Sir ke 12 reference videos + 1 Pinterest reference se bane 13 styles hain:
Ref 1 Orange Hook, Ref 2 Neon Business, Ref 3 Hook Quote, Ref 4 Luxury
Property (teal), Ref 5 Elegant Spanish, Ref 6 Cyan Glow, Ref 7 Soft White,
Ref 8 Colour Pop, Ref 9 Comment Reply, Ref 10 Elegant Gold,
Ref 11 Behind Presenter, Ref 12 Luxury Serif, Ref 13 Pinterest Gold. Koi bhi card pick karke
seedha apne video par apply kar sakte ho.
Hindi/Gujarati speech detect hone par script font automatic lag jata hai.

## Chalana (laptop)

Windows: `run.bat` double-click karo, phir browser me
`http://localhost:5002` kholo. Python aur ffmpeg chahiye.

Linux/Mac:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

## Live deploy (Render)

Repo ko Render par Docker Web Service banao, `render.yaml` ready hai.
Free server par pehli baar Whisper model download hoga, isliye pehla
caption job slow ho sakta hai.

## Sach / limits (honest)

- Style extraction ek **frame-analysis estimate** hai, OCR nahi hai.
  Exact font pehchanna possible nahi, isliye closest preset lagta hai.
  Sample me captions bade aur saaf dikhne chahiye, warna detection
  galat ho sakta hai. Sab values Step 2 me badli ja sakti hain.
- Words-per-caption aur CAPITAL letters sample se detect nahi hote,
  ye preset se aate hain.
- Caption accuracy audio ki safai par hai. Music, shor ya overlapping
  awaaz me galtiyan hongi. `base`/`small` model zyada sahi par slow hai.
- Lambi video = zyada time. Free server ki RAM/disk hi asli limit hai,
  server restart par files saaf ho sakti hain, output turant download karo.
- Sirf apna ya permission wala content upload karo.

## Update: gallery + multi-language (16 Dec)

- **Reference style gallery:** Step 2 me ready-made style cards dikhte hain
  (caption mock preview, colour swatches, animation). Koi bhi card pick
  karo, style seedha apply ho jata hai aur preview automatic ban jata hai.
  Sample videos upload karne par unke thumbnail cards bhi gallery me aate
  hain: combined learned style card + har reference video ka apna card,
  kisi par bhi tap karke wahi style raw video par apply kar sakte ho.
- **Multi-language captions:** Auto detect ke saath Hindi, English,
  Gujarati, Marathi, Punjabi, Bengali, Tamil, Telugu, Kannada, Malayalam,
  Odia, Urdu, Assamese, Nepali, Sinhala, Spanish, French, German,
  Portuguese, Italian, Arabic, Russian, Japanese, Korean, Chinese aur
  Indonesian. Language ke hisaab se script font automatic lag jata hai
  (Gujarati ke liye Noto Sans Gujarati, Hindi ke liye Devanagari, aadi),
  taaki captions sahi script me render hon. Language badalne par preview
  text bhi usi language me ho jata hai.
- **Preview clipping fix:** Caption width ab asli font metrics se measure
  hoti hai aur karaoke highlight scale fit ke hisaab se lagta hai, isliye
  lambi caption line frame ke bahar nahi jaati.

## Update: MOV / HEVC / badi file fix

- iPhone ke `.MOV` (HEVC/H.265, 10-bit, rotation metadata wale) aur badi
  files ab sahi read hoti hain: pehle ffprobe (bade probesize ke saath),
  phir `ffmpeg -i` parse, phir ek frame decode karke size, teeno fallback
  hain. Portrait MOV ki rotation bhi handle hoti hai, caption sahi jagah
  lagta hai.
- Sample videos ke frames ffmpeg se convert hote hain (fast seek fail ho
  to accurate seek, phir thumbnail filter), isliye MOV sample bhi chalega.
- Localhost par "Could not read this video file" ka sabse aam kaaran
  ffmpeg ka PATH me na hona tha. Ab app ffmpeg ko aam Windows jagahon
  (winget/chocolatey/scoop/C:\ffmpeg) me bhi dhundhta hai, `run.bat`
  khud check karke winget se install kar deta hai, aur error me saaf
  likha aata hai ki kya karna hai. ffmpeg install ke baad `run.bat`
  band karke dobara chalao.
- File kharab ho, video/audio track na ho, to error me wajah saaf
  dikhegi, generic message nahi.
