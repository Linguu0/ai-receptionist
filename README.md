# AI Voice Receptionist 🤖📞

> Powered by **NVIDIA Nemotron** + **Pipecat** + **Twilio**

An AI-powered voice receptionist that answers phone calls on your behalf using NVIDIA's state-of-the-art speech AI models. When someone calls your number and you don't pick up, the call is forwarded to this AI agent which greets the caller, takes messages, and responds naturally.

## Architecture

```
Caller → Your Phone → (forwarded) → Twilio Number → WebSocket → This Server
                                                                    │
                                                     ┌──────────────┤
                                                     ▼              ▼
                                                  NVIDIA          NVIDIA
                                                  ASR (STT)       TTS
                                                     │              ▲
                                                     ▼              │
                                                  NVIDIA LLM ──────┘
                                                  (Nemotron)
```

## Setup Guide (10 minutes)

### Step 1: Get Your Free API Keys

1. **NVIDIA API Key** (free trial):
   - Go to [build.nvidia.com](https://build.nvidia.com/explore/discover)
   - Sign in / Create account
   - Click any model → "Get API Key"
   - Copy the key starting with `nvapi-...`

2. **Twilio Account** (free trial, $15.50 credit):
   - Go to [twilio.com](https://www.twilio.com/try-twilio)
   - Sign up for free
   - From Dashboard, note your **Account SID** and **Auth Token**
   - Buy a phone number (free with trial) → Phone Numbers → Buy a Number

### Step 2: Configure Environment

```bash
cd ai-receptionist
cp .env.example .env
```

Edit `.env` and fill in your keys:
```
NVIDIA_API_KEY=nvapi-your-key-here
TWILIO_ACCOUNT_SID=ACyour-sid-here
TWILIO_AUTH_TOKEN=your-token-here
```

### Step 3: Install Dependencies

```bash
pip install -r requirements.txt
```

### Step 4: Start the Server

```bash
python main.py
```

### Step 5: Expose with ngrok (for testing)

In a new terminal:
```bash
ngrok http 8765
```

Copy the `https://xxxxx.ngrok-free.app` URL.

### Step 6: Configure Twilio

1. Go to [Twilio Console](https://console.twilio.com/) → Phone Numbers → Your Number
2. Under **Voice Configuration**:
   - Set "A call comes in" webhook to: `https://YOUR_NGROK_URL/voice`
   - Method: `POST`
3. Save

### Step 7: Forward Your Existing Number

On your phone, set up **Conditional Call Forwarding**:

**For Android:**
- Settings → Call Settings → Call Forwarding
- Set "Forward when busy" / "Forward when unanswered" to your **Twilio number**

**For iPhone:**
- Settings → Phone → Call Forwarding → Enable → Enter your **Twilio number**

**Using Dialer Codes (works on most carriers):**
- Forward when no answer: `**61*TWILIO_NUMBER#`
- Forward when busy: `**67*TWILIO_NUMBER#`
- Forward when unreachable: `**62*TWILIO_NUMBER#`

### Step 8: Test It!

Call your own number from another phone. Don't pick up. The AI receptionist should answer! 🎉

## Customizing the Receptionist

Edit the `SYSTEM_PROMPT` in `main.py` to change:
- The receptionist's name (default: "Nova")
- Your name (default: "Sunny")
- How it greets callers
- What information it collects
- How it handles different types of calls

## Files

| File | Description |
|------|-------------|
| `main.py` | Main server with FastAPI, Twilio webhook, and Pipecat pipeline |
| `requirements.txt` | Python dependencies |
| `.env.example` | Template for API keys |
| `README.md` | This file |

## Troubleshooting

- **"NVIDIA_API_KEY not set"**: Make sure your `.env` file has the key
- **Call goes to voicemail**: Check that call forwarding is set correctly
- **No audio response**: Check ngrok is running and Twilio webhook URL is correct
- **Slow responses**: NVIDIA's cloud API has some cold-start latency on first call
