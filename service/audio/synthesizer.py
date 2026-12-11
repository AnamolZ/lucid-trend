"""High-fidelity server-side neural audio narration synthesizer using Edge TTS."""

import os
import re
import asyncio
import logging
from service.tursodb.client import TursoDBService
from service.storage.r2_client import get_r2_client

DEFAULT_VOICE = "en-US-AvaNeural"
FALLBACK_VOICE = "en-US-EmmaNeural"

def clean_markdown_for_speech(title: str, markdown_content: str) -> str:
    """Transforms raw Markdown article text into natural spoken narration prose."""
    if not markdown_content:
        return title or ""

    text = markdown_content

    # 1. Remove image tags: ![alt](url)
    text = re.sub(r"!\[.*?\]\(.*?\)", "", text)

    # 2. Replace code blocks with descriptive speech pauses
    text = re.sub(r"```[\w]*\n.*?\n```", " Code snippet omitted for audio narration. ", text, flags=re.DOTALL)

    # 3. Simplify inline code: `code` -> code
    text = re.sub(r"`([^`]+)`", r"\1", text)

    # 4. Simplify markdown links: [label](url) -> label
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)

    # 5. Remove heading markers (e.g. # Title -> Title)
    text = re.sub(r"^\s*#{1,6}\s+", "", text, flags=re.MULTILINE)

    # 6. Remove blockquote markers, horizontal rules, and list bullets
    text = re.sub(r"^\s*>\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)

    # 7. Remove emphasis markers (**bold**, *italic*, __bold__)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"_([^_]+)_", r"\1", text)

    # 8. Normalize spacing and punctuation pauses
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n\n", text).strip()

    # Prepend title with clean brief pause
    intro = f"{title}.\n\n"
    full_narrative = intro + text

    # Cap narrative length if exceptionally verbose (keeps audio crisp and under 10 minutes)
    words = full_narrative.split()
    if len(words) > 1600:
        full_narrative = " ".join(words[:1600]) + " ... Full article continues on News Macro."

    return full_narrative


async def synthesize_audio_async(
    post_id: str,
    title: str,
    content: str,
    output_dirs: list = None,
    voice: str = DEFAULT_VOICE
) -> str:
    """Asynchronously synthesizes an article's narrative into an .m4a audio file and uploads to R2."""
    import edge_tts
    import io

    if not post_id:
        return ""

    # Initialize R2 client
    r2_client = get_r2_client()

    narrative_text = clean_markdown_for_speech(title, content)
    filename = f"{post_id}.m4a"

    try:
        logging.info(f"[AudioSynthesizer] Synthesizing narration for '{post_id}' using {voice}...")
        comm = edge_tts.Communicate(narrative_text, voice)

        # Collect audio bytes from stream
        audio_bytes = b""
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                audio_bytes += chunk["data"]

        if not audio_bytes:
            raise ValueError(f"Edge TTS returned empty audio stream for '{post_id}' using {voice}")

        # Upload to R2 if available
        if r2_client and r2_client.is_available:
            public_url = await r2_client.upload_bytes(
                audio_bytes,
                f"audio/{filename}",
                content_type="audio/mp4",
            )
            logging.info(f"[AudioSynthesizer] Successfully uploaded audio to R2: {public_url}")

            # Update Turso DB record with R2 URL
            try:
                turso = TursoDBService()
                turso.update_post_audio(post_id, public_url)
            except Exception as db_err:
                logging.error(f"[AudioSynthesizer] Failed updating Turso audio_url for '{post_id}': {db_err}")

            return public_url
        else:
            # Fallback to local file storage
            logging.warning(f"[AudioSynthesizer] R2 not available, falling back to local storage for {post_id}")

            if output_dirs is None:
                base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                output_dirs = [
                    os.path.join(base_dir, "public", "audio"),
                    os.path.join(os.path.dirname(base_dir), "news-macro", "public", "audio"),
                ]

            for d in output_dirs:
                os.makedirs(d, exist_ok=True)

            tmp_filename = f"{post_id}.tmp.m4a"
            primary_path = os.path.join(output_dirs[0], filename)
            tmp_primary_path = os.path.join(output_dirs[0], tmp_filename)

            # Atomic write
            with open(tmp_primary_path, "wb") as f:
                f.write(audio_bytes)
            os.replace(tmp_primary_path, primary_path)

            # Mirror file to secondary destinations
            for dest_dir in output_dirs[1:]:
                try:
                    dest_path = os.path.join(dest_dir, filename)
                    tmp_dest_path = os.path.join(dest_dir, tmp_filename)
                    with open(tmp_dest_path, "wb") as f:
                        f.write(audio_bytes)
                    os.replace(tmp_dest_path, dest_path)
                except Exception as mirror_err:
                    logging.warning(f"[AudioSynthesizer] Failed mirroring audio to {dest_dir}: {mirror_err}")

            audio_url = f"/audio/{filename}"
            logging.info(f"[AudioSynthesizer] Successfully synthesized {len(audio_bytes)} bytes audio: {audio_url}")

            # Update Turso DB record
            try:
                turso = TursoDBService()
                turso.update_post_audio(post_id, audio_url)
            except Exception as db_err:
                logging.error(f"[AudioSynthesizer] Failed updating Turso audio_url for '{post_id}': {db_err}")

            return audio_url

    except Exception as e:
        logging.error(f"[AudioSynthesizer] Synthesis error for '{post_id}' with {voice}: {e}")
        if voice != FALLBACK_VOICE:
            logging.info(f"[AudioSynthesizer] Retrying synthesis with fallback voice: {FALLBACK_VOICE}")
            return await synthesize_audio_async(post_id, title, content, output_dirs, voice=FALLBACK_VOICE)

    return ""


def synthesize_audio(post_id: str, title: str, content: str) -> str:
    """Synchronous convenience wrapper for audio synthesis."""
    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                return ex.submit(asyncio.run, synthesize_audio_async(post_id, title, content)).result()
        else:
            return asyncio.run(synthesize_audio_async(post_id, title, content))
    except Exception as e:
        logging.error(f"[AudioSynthesizer] Synchronous wrapper error: {e}")
        return ""

generate_post_audio = synthesize_audio
