import asyncio
import json
import logging
from typing import Any

import aiohttp

from src.config import IMAGE_MODEL_OPTIONS, KIE_API_KEY, KIE_CALLBACK_URL

logger = logging.getLogger(__name__)


class KieClient:
    """
    Адаптер под актуальные KIE endpoints.

    Важно:
    - text-to-image идёт через `grok-imagine/text-to-image`
    - song generation идёт через `suno-api /generate`
    - TTS fallback идёт через `elevenlabs/text-to-dialogue-v3`
    """

    def __init__(self):
        self.headers = {
            "Authorization": f"Bearer {KIE_API_KEY}",
            "Content-Type": "application/json",
        }
        self.base_url = "https://api.kie.ai/api/v1"

    async def _post_json(self, url: str, payload: dict, timeout: int = 45) -> dict:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                headers=self.headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise Exception(f"KIE HTTP {resp.status}: {text[:500]}")
                data = json.loads(text)
                if data.get("code") != 200:
                    raise Exception(f"KIE API error: {data.get('msg', 'unknown error')}")
                return data

    async def _get_json(self, url: str, params: dict, timeout: int = 30) -> dict:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                url,
                headers={"Authorization": f"Bearer {KIE_API_KEY}"},
                params=params,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise Exception(f"KIE HTTP {resp.status}: {text[:500]}")
                data = json.loads(text)
                if data.get("code") != 200:
                    raise Exception(f"KIE API error: {data.get('msg', 'unknown error')}")
                return data

    async def _poll_until_ready(
        self,
        url: str,
        task_id: str,
        *,
        timeout: int = 300,
        interval: int = 4,
        ready_parser,
    ):
        elapsed = 0
        last_error = None
        while elapsed < timeout:
            data = await self._get_json(url, {"taskId": task_id})
            try:
                ready, result = ready_parser(data.get("data") or {})
            except Exception as error:
                last_error = error
                ready = False
                result = None

            if ready:
                return result

            await asyncio.sleep(interval)
            elapsed += interval

        if last_error:
            raise last_error
        raise TimeoutError(f"KIE task {task_id} timed out after {timeout}s")

    async def generate_image(
        self,
        prompt: str,
        image_size: str = "1:1",
        output_format: str = "png",
        nsfw_checker: bool = True,
        model: str | None = None,
    ) -> str:
        urls = await self.generate_images(
            prompt,
            image_size=image_size,
            output_format=output_format,
            nsfw_checker=nsfw_checker,
            model=model,
        )
        if not urls:
            raise Exception("KIE image generation returned no images")
        return urls[0]

    async def generate_images(
        self,
        prompt: str,
        image_size: str = "1:1",
        output_format: str = "png",
        nsfw_checker: bool = True,
        model: str | None = None,
    ) -> list[str]:
        """
        Текстовая генерация изображения.
        Поддерживает:
        - grok-imagine/text-to-image
        - nano-banana-pro
        """
        _ = (output_format, nsfw_checker)
        aspect_ratio = image_size if image_size in {"1:1", "16:9", "9:16", "4:3", "3:4"} else "1:1"
        backend_model = IMAGE_MODEL_OPTIONS.get((model or "").strip(), model or "grok-imagine/text-to-image")

        if backend_model == "nano-banana-pro":
            create_payload = {
                "model": backend_model,
                "input": {
                    "prompt": prompt,
                    "aspect_ratio": aspect_ratio,
                    "resolution": "1K",
                    "output_format": "jpg",
                },
            }
        else:
            resolution = "1536x864" if aspect_ratio == "16:9" else "1024x1024"
            create_payload = {
                "model": backend_model,
                "input": {
                    "prompt": prompt,
                    "aspect_ratio": aspect_ratio,
                    "resolution": resolution,
                },
            }

        create = await self._post_json(
            f"{self.base_url}/jobs/createTask",
            create_payload,
        )
        task_id = create["data"]["taskId"]

        def parser(task_data: dict):
            result_json = task_data.get("resultJson")
            if result_json:
                try:
                    result = json.loads(result_json)
                except Exception:
                    result = {}
                urls = result.get("resultUrls") or result.get("result_urls") or []
                if urls:
                    return True, urls

            state = (task_data.get("state") or "").lower()
            if state == "fail":
                raise Exception(task_data.get("failMsg") or "KIE image generation failed")
            return False, None

        return await self._poll_until_ready(
            f"{self.base_url}/jobs/recordInfo",
            task_id,
            timeout=180,
            interval=4,
            ready_parser=parser,
        )

    async def generate_music(self, prompt: str, model: str | None = None) -> str:
        """
        Генерация музыки через Suno-compatible KIE API.

        Поддерживает два режима:
        - простой prompt
        - структурированный prompt из llm_router (TITLE / TYPE / STYLE / LYRICS)
        """
        payload = self._build_music_payload(prompt, model)
        create = await self._post_json(f"{self.base_url}/generate", payload, timeout=60)
        task_id = create["data"]["taskId"]

        def parser(task_data: dict):
            # Suno task details у KIE приходят в response с аудио-ссылками.
            response = task_data.get("response") or {}
            candidate_urls = []

            for key in (
                "audioUrl",
                "audio_url",
                "sourceAudioUrl",
                "source_audio_url",
            ):
                if response.get(key):
                    candidate_urls.append(response[key])

            for key in ("clips", "audios", "items", "songs", "sunoData"):
                items = response.get(key) or []
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        for field in (
                            "audioUrl",
                            "audio_url",
                            "sourceAudioUrl",
                            "source_audio_url",
                            "streamAudioUrl",
                            "sourceStreamAudioUrl",
                            "stream_audio_url",
                        ):
                            if item.get(field):
                                candidate_urls.append(item[field])

            if candidate_urls:
                return True, candidate_urls[0]

            # если есть явный флаг ошибки/статус
            if response.get("errorMessage"):
                raise Exception(response["errorMessage"])

            status = (task_data.get("status") or task_data.get("state") or "").lower()
            if status in {"failed", "error"}:
                raise Exception(task_data.get("errorMessage") or "KIE music generation failed")

            return False, None

        return await self._poll_until_ready(
            f"{self.base_url}/generate/record-info",
            task_id,
            timeout=420,
            interval=5,
            ready_parser=parser,
        )

    async def speech_to_text(self, audio_bytes: bytes, filename: str = "voice.ogg") -> str:
        """
        STT через elevenlabs/speech-to-text.
        """
        url = f"{self.base_url}/jobs/createTask"
        form = aiohttp.FormData()
        form.add_field("model", "elevenlabs/speech-to-text")
        form.add_field("audio", audio_bytes, filename=filename, content_type="audio/ogg")

        headers = {"Authorization": f"Bearer {KIE_API_KEY}"}
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                headers=headers,
                data=form,
                timeout=aiohttp.ClientTimeout(total=45),
            ) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise Exception(f"KIE STT HTTP {resp.status}: {text[:500]}")
                data = json.loads(text)
                if data.get("code") != 200 or not data.get("data"):
                    raise Exception(f"KIE STT API error: {data.get('msg', 'unknown error')}")
                task_id = data["data"]["taskId"]

        def parser(task_data: dict):
            result_json = task_data.get("resultJson")
            if result_json:
                try:
                    result = json.loads(result_json)
                except Exception:
                    result = {}
                obj = result.get("resultObject") or result
                if obj.get("text"):
                    return True, obj["text"].strip()

            state = (task_data.get("state") or "").lower()
            if state == "fail":
                raise Exception(task_data.get("failMsg") or "KIE STT failed")
            return False, None

        return await self._poll_until_ready(
            f"{self.base_url}/jobs/recordInfo",
            task_id,
            timeout=90,
            interval=3,
            ready_parser=parser,
        )

    async def text_to_speech(self, text: str, voice_id: str | None = None) -> bytes:
        """
        Fallback TTS через elevenlabs/text-to-dialogue-v3.
        Поддерживаем только гарантированно рабочие голоса KIE docs.
        """
        voice = self._map_voice_for_kie(voice_id)
        create = await self._post_json(
            f"{self.base_url}/jobs/createTask",
            {
                "model": "elevenlabs/text-to-dialogue-v3",
                "input": {
                    "dialogue": [{"text": text[:2000], "voice": voice}],
                    "stability": 0.5,
                },
            },
            timeout=45,
        )
        task_id = create["data"]["taskId"]

        def parser(task_data: dict):
            result_json = task_data.get("resultJson")
            if result_json:
                try:
                    result = json.loads(result_json)
                except Exception:
                    result = {}

                urls = result.get("resultUrls") or []
                if urls:
                    return True, urls[0]

            state = (task_data.get("state") or "").lower()
            if state == "fail":
                raise Exception(task_data.get("failMsg") or "KIE TTS failed")
            return False, None

        audio_url = await self._poll_until_ready(
            f"{self.base_url}/jobs/recordInfo",
            task_id,
            timeout=120,
            interval=3,
            ready_parser=parser,
        )

        async with aiohttp.ClientSession() as session:
            async with session.get(audio_url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                if resp.status != 200:
                    raise Exception(f"KIE TTS download error {resp.status}")
                return await resp.read()

    def _map_voice_for_kie(self, voice_id: str | None) -> str:
        mapping = {
            "rachel": "Brian",
            "bella": "Brian",
            "adam": "Adam",
            None: "Adam",
        }
        return mapping.get((voice_id or "").lower(), "Adam")

    def _build_music_payload(self, prompt: str, model: str | None) -> dict:
        text = (prompt or "").strip()
        title = "New Track"
        style = text
        lyrics = ""
        instrumental = True

        if "TITLE:" in text or "TYPE:" in text or "STYLE:" in text:
            title = self._extract_block(text, "TITLE") or title
            track_type = (self._extract_block(text, "TYPE") or "").lower()
            style = self._extract_block(text, "STYLE") or style
            lyrics = self._extract_block(text, "LYRICS") or ""
            instrumental = "instrumental" in track_type and not lyrics.strip()
        else:
            instrumental = True

        requested_model = (model or "").lower()
        music_model = "V5_5" if requested_model in {"", "suno-5.5", "wavespeed-auto"} else "V4_5PLUS"
        payload: dict[str, Any] = {"model": music_model}

        if lyrics or not instrumental:
            payload.update(
                {
                    "callBackUrl": KIE_CALLBACK_URL,
                    "customMode": True,
                    "instrumental": False,
                    "title": title[:80],
                    "style": style[:1000],
                    "prompt": lyrics[:5000] if lyrics else text[:5000],
                }
            )
        else:
            payload.update(
                {
                    "callBackUrl": KIE_CALLBACK_URL,
                    "customMode": True,
                    "instrumental": True,
                    "title": title[:80],
                    "style": style[:1000],
                }
            )

        return payload

    def _extract_block(self, text: str, label: str) -> str:
        marker = f"{label}:"
        idx = text.find(marker)
        if idx == -1:
            return ""
        rest = text[idx + len(marker):]
        next_markers = ["\n\nTITLE:", "\n\nTYPE:", "\n\nSTYLE:", "\n\nLYRICS:"]
        end = len(rest)
        for next_marker in next_markers:
            pos = rest.find(next_marker)
            if pos != -1:
                end = min(end, pos)
        return rest[:end].strip()


kie = KieClient()
