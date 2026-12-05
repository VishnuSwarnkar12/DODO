"""
DODO — skills/webcam_vision.py
Webcam capture, real-time preview, and AI vision analysis.

Capabilities:
  1. Instant Snapshot: Grab a frame and run YOLOv8 object detection
  2. Vision Analysis: Send frame to Vision AI for contextual answering
  3. Live Preview: Open a live camera window with real-time YOLO bounding boxes
"""

from __future__ import annotations

import base64
import io
import logging
import sys
import threading
import time
from typing import Optional, Tuple

import cv2
from PIL import Image

from core.memory import load_config
from core.object_recognition import recognize_objects, recognize_objects_summary

logger = logging.getLogger(__name__)

# ── Live Preview State ────────────────────────────────────────────────────────
_preview_thread: Optional[threading.Thread] = None
_preview_stop = threading.Event()


def _open_camera(device_index: int = 0) -> cv2.VideoCapture:
    """Open webcam using DirectShow on Windows for <1s startup instead of slow MSMF."""
    if sys.platform == "win32":
        cap = cv2.VideoCapture(device_index, cv2.CAP_DSHOW)
        if cap.isOpened():
            return cap
        cap.release()
    return cv2.VideoCapture(device_index)


def is_camera_available(device_index: int = 0) -> bool:
    """Check if webcam is accessible."""
    try:
        cap = _open_camera(device_index)
        if not cap.isOpened():
            return False
        ret, _ = cap.read()
        cap.release()
        return bool(ret)
    except Exception:
        return False


def capture_webcam_frame(device_index: int = 0) -> Optional[Image.Image]:
    """Capture a high-definition frame from the webcam with sensor warmup."""
    try:
        cap = _open_camera(device_index)
        if not cap.isOpened():
            logger.warning("Could not open webcam device %s", device_index)
            return None

        # Request 720p HD resolution for sharp object boundaries
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)

        # Discard warmup frames so hardware auto-exposure, auto-focus & white-balance settle
        ret = False
        frame = None
        for _ in range(7):
            ret, frame = cap.read()
        cap.release()

        if not ret or frame is None:
            return None

        # Convert BGR (OpenCV) to RGB (PIL)
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        return Image.fromarray(rgb_frame)
    except Exception as e:
        logger.error("Failed to capture webcam frame: %s", e)
        return None


def capture_webcam_b64(device_index: int = 0, quality: int = 80) -> Tuple[Optional[str], Optional[Image.Image]]:
    """Capture webcam frame and return (base64_jpeg_string, PIL_image)."""
    img = capture_webcam_frame(device_index)
    if img is None:
        return None, None

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    b64_str = base64.b64encode(buf.getvalue()).decode("utf-8")
    return b64_str, img


def detect_objects_camera(device_index: int = 0) -> str:
    """
    Capture a webcam frame and run local YOLOv8 object recognition (+ face expression if person visible).
    Returns human-readable detections even offline.
    """
    b64_str, pil_img = capture_webcam_b64(device_index=device_index)
    if pil_img is None or b64_str is None:
        return "⚠️ Could not access your webcam. Make sure no other application is using it."

    parts = []
    try:
        yolo_summary = recognize_objects_summary(pil_img)
        parts.append(f"📷 Camera Object Detection (YOLOv8): {yolo_summary}")
    except Exception as e:
        parts.append(f"⚠️ Local YOLOv8 detector unavailable: {e}")

    try:
        import skills.face_expression as fe
        face_data = fe.analyze_face(pil_img)
        if face_data.get("face_detected"):
            parts.append(f"🙂 Expression: {face_data.get('summary', '')}")
    except Exception:
        pass

    return "\n".join(parts) if parts else "📷 Captured camera frame, no objects detected."


def analyze_webcam(question: str = "What do you see through the camera?") -> str:
    """
    Look through the webcam and answer what is seen.
    Uses a 2-tier pipeline:
      1. Local YOLOv8 model detects objects instantly (0 ms API latency, 100% offline).
      2. Vision LLM (via core.model_manager) analyzes the frame with YOLO detections as context.
      3. Graceful fallback to YOLOv8 detection summary if no Vision LLM is reachable.
    """
    b64_str, pil_img = capture_webcam_b64()
    if pil_img is None or b64_str is None:
        return "⚠️ Could not access your webcam. Make sure no other application is using it."

    # Tier 1: Local YOLOv8 detection
    try:
        yolo_summary = recognize_objects_summary(pil_img)
    except Exception as e:
        yolo_summary = f"(Local detection error: {e})"

    # Tier 2: Dynamic Vision LLM candidates from model_manager
    try:
        from core.model_manager import get_all_vision_candidates, on_model_failure
        vision_candidates = get_all_vision_candidates()
    except Exception:
        vision_candidates = []

    prompt_text = (
        "You are DODO looking through the user's webcam. "
        "Provide an observant, natural, and direct response to the user's question.\n"
        "- If asked about the person: describe their appearance, facial features, expressions, and clothing.\n"
        "- If asked about objects or what they are holding: carefully identify handheld items, accessories, tools, and background objects.\n"
        f"- Local YOLOv8 detector noted: {yolo_summary}.\n\n"
        f"User's Question: {question}"
    )

    for client, model in vision_candidates:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt_text},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_str}"}}
                    ]
                }],
                max_tokens=1024,
                temperature=0.3,
                timeout=20,
            )
            content = (response.choices[0].message.content or "").strip() if response.choices else ""
            if content:
                if yolo_summary and "Detected:" in yolo_summary:
                    return f"{content}\n\n🔍 {yolo_summary}"
                return content
        except Exception as e:
            logger.warning("Vision model %s failed on webcam frame (%s), trying next candidate", model, e)
            if any(k in str(e) for k in ("404", "410", "400", "not found", "gone", "no longer")):
                try:
                    on_model_failure(model, str(e))
                except Exception:
                    pass

    # Fallback to local YOLO detection if all cloud vision providers fail
    return f"📷 Camera feed snapshot (local YOLOv8 detection):\n{yolo_summary}"


def start_camera_preview(device_index: int = 0) -> str:
    """
    Launch a real-time live preview window with YOLOv8 bounding boxes.
    Runs in a background thread so the rest of DODO remains responsive.
    Press 'q' in the camera window to close.
    """
    global _preview_thread, _preview_stop

    if _preview_thread and _preview_thread.is_alive():
        return "Camera preview is already active."

    _preview_stop.clear()

    def _preview_loop():
        try:
            from core.object_recognition import _get_model
            model = _get_model()
        except Exception:
            model = None

        cap = _open_camera(device_index)
        if not cap.isOpened():
            logger.error("Failed to open camera for preview.")
            return

        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)

        window_name = "DODO — Live Camera Preview (Press 'q' to close)"
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)

        prev_time = time.time()
        fps = 0.0

        while not _preview_stop.is_set():
            ret, frame = cap.read()
            if not ret or frame is None:
                break

            curr_time = time.time()
            fps = 0.9 * fps + 0.1 * (1.0 / max(curr_time - prev_time, 1e-4))
            prev_time = curr_time

            # Run YOLO object detection
            if model:
                try:
                    results = model(frame, conf=0.40, iou=0.45, verbose=False)
                    frame = results[0].plot()
                except Exception:
                    pass

            # Run Face Landmark & Expression Recognition
            try:
                import skills.face_expression as fe
                face_data = fe.analyze_face(frame)
                frame = fe.draw_face_annotations(frame, face_data)
            except Exception:
                pass

            # Overlay title and FPS
            cv2.putText(
                frame,
                f"DODO Vision & Expression Engine | FPS: {fps:.1f} | Press 'q' to close",
                (12, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                (0, 255, 170),
                2,
                cv2.LINE_AA,
            )

            cv2.imshow(window_name, frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord('q') or cv2.getWindowProperty(window_name, cv2.WND_PROP_VISIBLE) < 1:
                break

        cap.release()
        cv2.destroyAllWindows()

    _preview_thread = threading.Thread(target=_preview_loop, daemon=True)
    _preview_thread.start()
    return "📷 Live camera preview started. A window has opened with real-time detection."


def stop_camera_preview() -> str:
    """Close the live camera preview window."""
    global _preview_thread, _preview_stop
    if _preview_thread and _preview_thread.is_alive():
        _preview_stop.set()
        _preview_thread.join(timeout=2.0)
        cv2.destroyAllWindows()
        return "Camera preview closed."
    return "Camera preview is not running."
