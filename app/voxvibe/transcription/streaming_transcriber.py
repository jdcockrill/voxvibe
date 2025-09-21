"""Streaming transcriber implementation using chunked processing."""

import logging
import threading
import time
from collections import deque
from typing import Callable, Optional, List, Tuple
import queue

import numpy as np
from faster_whisper import WhisperModel

from .base import BaseTranscriber
from ..event_bus import get_event_bus, TranscriptEventType

logger = logging.getLogger(__name__)


class StreamingTranscriber(BaseTranscriber):
    """
    Streaming transcriber that processes audio in real-time chunks.
    
    This implementation provides real-time transcription by:
    1. Processing audio in small chunks (≤320ms)
    2. Maintaining a sliding window of recent audio
    3. Emitting partial and final transcripts via event bus
    4. Using faster-whisper for actual transcription
    """
    
    def __init__(self, config=None):
        """
        Initialize the streaming transcriber.
        
        Args:
            config: Configuration object with streaming settings
        """
        super().__init__(config)
        self.model = None
        self.event_bus = get_event_bus()
        
        # Streaming configuration
        self.chunk_size = getattr(config, 'chunk_size', 0.32)  # 320ms chunks
        self.overlap_size = getattr(config, 'overlap_size', 0.16)  # 160ms overlap
        self.max_window_size = getattr(config, 'max_window_size', 10.0)  # 10 second window
        self.min_speech_length = getattr(config, 'min_speech_length', 0.5)  # 500ms minimum
        
        # Audio buffer and processing
        self.sample_rate = 16000
        self.chunk_samples = int(self.chunk_size * self.sample_rate)
        self.overlap_samples = int(self.overlap_size * self.sample_rate)
        self.max_window_samples = int(self.max_window_size * self.sample_rate)
        
        # Streaming state
        self.audio_buffer = deque(maxlen=self.max_window_samples)
        self.is_streaming = False
        self.last_transcript = ""
        self.partial_transcript = ""
        self.speech_start_time = None
        self.last_process_time = 0
        
        # Threading
        self.processing_queue = queue.Queue()
        self.processing_thread = None
        self.stop_event = threading.Event()
        
        # Load model
        self._load_model()
    
    def _load_model(self):
        """Load the Whisper model for streaming."""
        try:
            if not hasattr(self.config, 'faster_whisper'):
                raise ValueError("StreamingTranscriber requires faster_whisper configuration")
            
            logger.info(f"Loading Whisper model for streaming: {self.config.faster_whisper.model}")
            
            # Use CPU for better compatibility with streaming
            device = "cpu" if self.config.faster_whisper.device == "auto" else self.config.faster_whisper.device
            compute_type = "int8" if self.config.faster_whisper.compute_type == "auto" else self.config.faster_whisper.compute_type
            
            self.model = WhisperModel(
                self.config.faster_whisper.model,
                device=device,
                compute_type=compute_type,
                download_root=os.path.expanduser("~/.cache/whisper"),
            )
            
            logger.info(f"Streaming model loaded successfully on {device} with {compute_type}")
            
        except Exception as e:
            logger.exception(f"Error loading streaming Whisper model: {e}")
            raise
    
    def start_streaming(self, chunk_callback: Optional[Callable[[np.ndarray], None]] = None):
        """
        Start streaming transcription mode.
        
        Args:
            chunk_callback: Optional callback to receive audio chunks
        """
        if self.is_streaming:
            logger.warning("Streaming already active")
            return
        
        logger.info("Starting streaming transcription")
        self.is_streaming = True
        self.stop_event.clear()
        self.audio_buffer.clear()
        self.last_transcript = ""
        self.partial_transcript = ""
        self.speech_start_time = None
        
        # Start processing thread
        self.processing_thread = threading.Thread(target=self._processing_loop, daemon=True)
        self.processing_thread.start()
    
    def stop_streaming(self):
        """Stop streaming transcription mode."""
        if not self.is_streaming:
            return
        
        logger.info("Stopping streaming transcription")
        self.is_streaming = False
        self.stop_event.set()
        
        # Wait for processing thread to finish
        if self.processing_thread and self.processing_thread.is_alive():
            self.processing_thread.join(timeout=2.0)
        
        # Process any remaining audio
        self._process_final_chunk()
    
    def insert_audio_chunk(self, audio_chunk: np.ndarray):
        """
        Insert an audio chunk for streaming processing.
        
        Args:
            audio_chunk: Audio data chunk (float32, mono, 16kHz)
        """
        if not self.is_streaming:
            return
        
        # Preprocess audio
        audio_chunk = self.preprocess_audio(audio_chunk)
        
        # Add to buffer
        self.audio_buffer.extend(audio_chunk)
        
        # Queue for processing if we have enough audio
        if len(self.audio_buffer) >= self.chunk_samples:
            current_time = time.time()
            
            # Extract chunk for processing
            chunk_data = np.array(list(self.audio_buffer)[-self.chunk_samples:])
            
            # Queue processing with timestamp
            try:
                self.processing_queue.put((chunk_data.copy(), current_time), block=False)
            except queue.Full:
                logger.warning("Processing queue full, dropping audio chunk")
    
    def _processing_loop(self):
        """Main processing loop for streaming transcription."""
        logger.debug("Streaming processing loop started")
        
        while not self.stop_event.is_set():
            try:
                # Get audio chunk with timeout
                chunk_data, timestamp = self.processing_queue.get(timeout=0.1)
                
                # Process the chunk
                self._process_audio_chunk(chunk_data, timestamp)
                
            except queue.Empty:
                continue
            except Exception as e:
                logger.exception(f"Error in streaming processing loop: {e}")
                self.event_bus.emit_error(f"Streaming processing error: {e}", time.time())
        
        logger.debug("Streaming processing loop stopped")
    
    def _process_audio_chunk(self, audio_chunk: np.ndarray, timestamp: float):
        """
        Process a single audio chunk for transcription.
        
        Args:
            audio_chunk: Audio data to process
            timestamp: Timestamp when chunk was received
        """
        try:
            # Skip if chunk is too short
            if len(audio_chunk) < self.sample_rate * self.min_speech_length:
                return
            
            # Transcribe with streaming-optimized settings
            segments, info = self.model.transcribe(
                audio_chunk,
                language=getattr(self.config.faster_whisper, 'language', 'en') if hasattr(self.config, 'faster_whisper') else 'en',
                beam_size=1,  # Use greedy decoding for speed
                best_of=1,
                temperature=0.0,
                condition_on_previous_text=True,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=300, max_speech_duration_s=5),
            )
            
            # Extract text from segments
            text_parts = []
            for segment in segments:
                if segment.text.strip():
                    text_parts.append(segment.text.strip())
            
            if not text_parts:
                return
            
            current_text = " ".join(text_parts).strip()
            
            # Determine if this is a partial or final transcript
            is_final = self._is_final_transcript(current_text, timestamp)
            
            if is_final:
                # Emit final transcript
                if current_text and current_text != self.last_transcript:
                    speech_end_time = timestamp
                    speech_start_time = self.speech_start_time or (timestamp - len(audio_chunk) / self.sample_rate)
                    
                    self.event_bus.emit_final_transcript(
                        current_text,
                        speech_start_time,
                        speech_end_time,
                        confidence=getattr(info, 'language_probability', None)
                    )
                    
                    self.last_transcript = current_text
                    self.speech_start_time = None
                    logger.info(f"Final transcript: {current_text}")
            else:
                # Emit partial transcript
                if current_text and current_text != self.partial_transcript:
                    if self.speech_start_time is None:
                        self.speech_start_time = timestamp - len(audio_chunk) / self.sample_rate
                    
                    self.event_bus.emit_partial_transcript(
                        current_text,
                        timestamp,
                        confidence=getattr(info, 'language_probability', None)
                    )
                    
                    self.partial_transcript = current_text
                    logger.debug(f"Partial transcript: {current_text}")
            
            self.last_process_time = timestamp
            
        except Exception as e:
            logger.exception(f"Error processing audio chunk: {e}")
            self.event_bus.emit_error(f"Chunk processing error: {e}", timestamp)
    
    def _is_final_transcript(self, text: str, timestamp: float) -> bool:
        """
        Determine if a transcript should be considered final.
        
        Args:
            text: Current transcript text
            timestamp: Current timestamp
            
        Returns:
            True if transcript should be final
        """
        # Consider final if text ends with sentence-ending punctuation
        if text.rstrip().endswith(('.', '!', '?')):
            return True
        
        # Consider final if there's been a pause in processing
        time_since_last = timestamp - self.last_process_time
        if time_since_last > 1.0:  # 1 second pause
            return True
        
        return False
    
    def _process_final_chunk(self):
        """Process any remaining audio when stopping streaming."""
        if len(self.audio_buffer) > 0:
            final_audio = np.array(list(self.audio_buffer))
            if len(final_audio) >= self.sample_rate * 0.1:  # At least 100ms
                self._process_audio_chunk(final_audio, time.time())
    
    # Legacy interface methods for compatibility
    
    def transcribe(self, audio_data: np.ndarray, language: Optional[str] = None) -> Optional[str]:
        """
        Traditional batch transcription method (for compatibility).
        
        Args:
            audio_data: Audio data to transcribe
            language: Language code
            
        Returns:
            Transcribed text or None
        """
        if self.model is None:
            logger.warning("Model not loaded")
            return None
        
        if not self.validate_audio(audio_data):
            return None
        
        try:
            # Use the parent class preprocessing
            audio_data = self.preprocess_audio(audio_data)
            
            # Use provided language or fall back to config
            transcribe_language = language
            if hasattr(self.config, 'faster_whisper') and not transcribe_language:
                transcribe_language = self.config.faster_whisper.language
            if transcribe_language == "auto":
                transcribe_language = None
            
            # Transcribe using faster-whisper with streaming-optimized settings
            segments, info = self.model.transcribe(
                audio_data,
                language=transcribe_language,
                beam_size=5,
                best_of=5,
                temperature=0.0,
                condition_on_previous_text=False,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=500, max_speech_duration_s=30),
            )
            
            # Combine segments
            text_parts = []
            for segment in segments:
                text_parts.append(segment.text.strip())
            
            if not text_parts:
                logger.warning("No speech detected in audio")
                return None
            
            full_text = " ".join(text_parts).strip()
            
            if full_text:
                logger.info(f"Batch transcribed ({info.language}, {info.language_probability:.2f}): {full_text}")
                return full_text
            else:
                logger.warning("Empty transcription result")
                return None
                
        except Exception as e:
            logger.exception(f"Batch transcription error: {e}")
            return None
    
    def get_available_models(self) -> List[str]:
        """Get list of available Whisper model sizes."""
        return [
            "tiny",
            "base", 
            "small",
            "medium",
            "large-v2",
            "large-v3",
        ]
    
    def get_supported_languages(self) -> List[str]:
        """Get list of supported language codes."""
        return [
            "en", "zh", "de", "es", "ru", "ko", "fr", "ja", "pt", "tr", "pl", "ca", "nl", "ar", "sv", "it", "id", "hi", "fi", "vi", "he", "uk", "el", "ms", "cs", "ro", "da", "hu", "ta", "no", "th", "ur", "hr", "bg", "lt", "la", "mi", "ml", "cy", "sk", "te", "fa", "lv", "bn", "sr", "az", "sl", "kn", "et", "mk", "br", "eu", "is", "hy", "ne", "mn", "bs", "kk", "sq", "sw", "gl", "mr", "pa", "si", "km", "sn", "yo", "so", "af", "oc", "ka", "be", "tg", "sd", "gu", "am", "yi", "lo", "uz", "fo", "ht", "ps", "tk", "nn", "mt", "sa", "lb", "my", "bo", "tl", "mg", "as", "tt", "haw", "ln", "ha", "ba", "jw", "su", "auto"
        ]