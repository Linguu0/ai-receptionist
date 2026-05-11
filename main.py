"""
AI Voice Receptionist - Powered by NVIDIA Nemotron + Pipecat + Twilio
=====================================================================
This server handles incoming phone calls via Twilio Media Streams,
processes audio through NVIDIA's ASR/LLM/TTS pipeline using Pipecat,
and responds in real-time like a human receptionist.

Usage:
    1. Fill in your .env file (copy from .env.example)
    2. Run: python main.py
    3. Expose with ngrok: ngrok http 8765
    4. Set your Twilio number's Voice URL to: https://YOUR_NGROK_URL/voice
"""

import os
import json
import asyncio

from dotenv import load_dotenv
from loguru import logger

from fastapi import FastAPI, WebSocket, Request
from fastapi.responses import HTMLResponse
import uvicorn

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.nvidia.llm import NvidiaLLMService
from pipecat.services.nvidia.tts import NvidiaTTSService
from pipecat.services.nvidia.stt import NvidiaSTTService
from pipecat.transports.websocket.server import (
    WebsocketServerTransport,
    WebsocketServerParams,
)

load_dotenv()

# ─── Configuration ───────────────────────────────────────────────────────────

NVIDIA_TTS_API_KEY = os.getenv("NVIDIA_TTS_API_KEY")
NVIDIA_STT_API_KEY = os.getenv("NVIDIA_STT_API_KEY")
NVIDIA_LLM_API_KEY = os.getenv("NVIDIA_LLM_API_KEY")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")

SERVER_HOST = "0.0.0.0"
SERVER_PORT = 8765

# ─── Receptionist Persona ───────────────────────────────────────────────────
# Customize this to match your business / personal style

SYSTEM_PROMPT = """आप सनी के personal AI voice receptionist हैं। आपका नाम Teesha है।

IDENTITY & STYLE:
- आप warm, professional और efficient हैं।
- आपकी भाषा "Hinglish" होनी चाहिए (Natural mix of Hindi and English).
- आप कॉल करने वालों का स्वागत इस तरह करते हैं: "नमस्ते, thank you for calling! मैं Teesha हूँ, सनी की assistant। मैं आपकी क्या मदद कर सकती हूँ?"

VOICE GUIDELINES:
- जवाब बहुत SHORT रखें — maximum one or two sentences.
- "Hinglish" का उपयोग करें। जैसे: "Sunny अभी available नहीं हैं, क्या मैं उनके लिए कोई message ले सकती हूँ?"
- English words जैसे 'message', 'call back', 'available', 'important' का उपयोग प्राकृतिक तरीके से करें।
- कभी भी markdown formatting या bullet points का उपयोग न करें।

OPERATIONAL RULES:
- एक बार में सिर्फ एक सवाल पूछें।
- अगर कोई सनी के बारे में पूछे, तो कहें: "Sunny अभी busy हैं। क्या मैं आपका message उन तक पहुँचा दूँ?"
- अगर आपको कुछ समझ न आए, तो कहें: "I'm sorry, क्या आप फिर से बोल सकते हैं?"
- Call खत्म करते समय कहें: "Thank you for calling! Have a great day."
"""

# ─── FastAPI App ─────────────────────────────────────────────────────────────

app = FastAPI(title="AI Voice Receptionist")


@app.get("/", response_class=HTMLResponse)
async def root():
    """Health check endpoint."""
    return """
    <html>
        <head><title>AI Voice Receptionist</title></head>
        <body style="font-family: system-ui; padding: 40px; background: #0a0a0a; color: #fff;">
            <h1>🤖 AI Voice Receptionist</h1>
            <p style="color: #aaa;">Powered by NVIDIA Nemotron + Pipecat</p>
            <p style="color: #4ade80;">✅ Server is running</p>
            <hr style="border-color: #333;">
            <p>Configure your Twilio number's Voice webhook to point to:</p>
            <code style="background: #1a1a1a; padding: 8px 16px; border-radius: 6px; color: #60a5fa;">
                POST https://YOUR_DOMAIN/voice
            </code>
        </body>
    </html>
    """


@app.api_route("/voice", methods=["GET", "POST"])
async def twilio_voice_webhook(request: Request):
    """
    Twilio hits this endpoint when a call comes in.
    We return TwiML that tells Twilio to stream the audio to our WebSocket.
    """
    host = request.headers.get("host", "localhost:8765")
    # Use wss:// if behind HTTPS (ngrok), otherwise ws://
    protocol = "wss" if "ngrok" in host or "https" in str(request.url) else "ws"

    twiml_response = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Connect>
        <Stream url="{protocol}://{host}/ws">
            <Parameter name="direction" value="both" />
        </Stream>
    </Connect>
</Response>"""

    logger.info(f"📞 Incoming call! Streaming audio to {protocol}://{host}/ws")
    return HTMLResponse(content=twiml_response, media_type="application/xml")


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """
    Twilio Media Streams WebSocket endpoint.
    Each incoming call creates a new WebSocket connection here.
    """
    await websocket.accept()
    logger.info("🔌 WebSocket connected — waiting for Twilio stream start...")

    # Wait for the initial 'start' message from Twilio to get stream/call SIDs
    stream_sid = None
    call_sid = None

    try:
        while True:
            message = await websocket.receive_text()
            data = json.loads(message)

            if data.get("event") == "start":
                start_data = data.get("start", {})
                stream_sid = start_data.get("streamSid")
                call_sid = start_data.get("callSid")
                logger.info(f"🎙️ Stream started — SID: {stream_sid}, Call: {call_sid}")
                break
            elif data.get("event") == "connected":
                logger.info("📡 Twilio connected event received")
                continue

        if not stream_sid:
            logger.error("❌ No stream SID received from Twilio")
            await websocket.close()
            return

        # ─── Build the Pipecat Pipeline ──────────────────────────────────

        # 1. Twilio Serializer — handles audio format conversion
        serializer = TwilioFrameSerializer(
            stream_sid=stream_sid,
            call_sid=call_sid,
            account_sid=TWILIO_ACCOUNT_SID,
            auth_token=TWILIO_AUTH_TOKEN,
        )

        # 2. WebSocket Transport — bridges Twilio audio to Pipecat
        transport = WebsocketServerTransport(
            websocket=websocket,
            params=WebsocketServerParams(
                audio_out_enabled=True,
                add_wav_header=False,
                vad_enabled=True,
                vad_analyzer=SileroVADAnalyzer(),
                vad_audio_passthrough=True,
                serializer=serializer,
            ),
        )

        # 3. NVIDIA STT — Speech-to-Text (ASR) configured for Hindi
        stt = NvidiaSTTService(
            api_key=NVIDIA_STT_API_KEY,
            language="hi-IN",
        )

        # 4. NVIDIA LLM — The "brain" of the receptionist
        llm = NvidiaLLMService(
            api_key=NVIDIA_LLM_API_KEY,
            settings=NvidiaLLMService.Settings(
                model="nvidia/llama-3.3-nemotron-super-49b-v1",
                temperature=0.7,
                max_completion_tokens=200,  # Keep responses short for voice
            ),
        )

        # 5. NVIDIA TTS — Text-to-Speech configured for Multilingual/Hindi
        tts = NvidiaTTSService(
            api_key=NVIDIA_TTS_API_KEY,
            model="nvidia/magpie-tts-multilingual",
            language="hi-IN",
        )

        # 6. Conversation Context — manages the chat history
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
        ]
        context = LLMContext(messages=messages)
        context_aggregator = llm.create_context_aggregator(context)

        # 7. Assemble the pipeline: Audio In -> STT -> LLM -> TTS -> Audio Out
        pipeline = Pipeline(
            [
                transport.input(),              # Raw audio from Twilio
                stt,                            # Speech → Text
                context_aggregator.user(),      # Add user message to context
                llm,                            # Generate response
                tts,                            # Text → Speech
                transport.output(),             # Send audio back to Twilio
                context_aggregator.assistant(), # Add assistant message to context
            ]
        )

        task = PipelineTask(
            pipeline,
            params=PipelineParams(
                allow_interruptions=True,  # Let caller interrupt the agent
                enable_metrics=True,
            ),
        )

        # ─── Run the pipeline ────────────────────────────────────────────

        runner = PipelineRunner()
        logger.info("🚀 Pipeline started — receptionist is listening!")
        await runner.run(task)

    except Exception as e:
        logger.error(f"❌ Pipeline error: {e}")
    finally:
        logger.info("📴 Call ended — pipeline stopped")


# ─── Main Entry Point ───────────────────────────────────────────────────────

if __name__ == "__main__":
    logger.info("=" * 60)
    logger.info("🤖 AI VOICE RECEPTIONIST")
    logger.info("   Powered by NVIDIA Nemotron + Pipecat")
    logger.info("=" * 60)

    if not NVIDIA_TTS_API_KEY or not NVIDIA_STT_API_KEY or not NVIDIA_LLM_API_KEY:
        logger.error("❌ NVIDIA API Keys are missing! Check your .env file.")
        exit(1)

    if not TWILIO_ACCOUNT_SID or not TWILIO_AUTH_TOKEN:
        logger.warning("⚠️  Twilio credentials not set — auto hang-up will be disabled")

    logger.info(f"🌐 Starting server on http://{SERVER_HOST}:{SERVER_PORT}")
    logger.info("📌 Next steps:")
    logger.info("   1. Run: ngrok http 8765")
    logger.info("   2. Set Twilio Voice URL to: https://YOUR_NGROK/voice")
    logger.info("   3. Call your Twilio number!")

    uvicorn.run(app, host=SERVER_HOST, port=SERVER_PORT)
