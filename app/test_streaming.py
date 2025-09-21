#!/usr/bin/env python3
"""
Test script for validating streaming transcription functionality.

This script tests:
1. Streaming transcription latency and accuracy
2. Event bus functionality
3. Configuration loading
4. Audio chunk processing
5. Comparison with batch processing
"""

import argparse
import asyncio
import logging
import sys
import time
import wave
from pathlib import Path
from typing import List, Tuple, Optional

import numpy as np

# Add the voxvibe package to the path
sys.path.insert(0, str(Path(__file__).parent))

from voxvibe.config import VoxVibeConfig, TranscriptionConfig, FasterWhisperConfig, StreamingConfig
from voxvibe.transcription.streaming_transcriber import StreamingTranscriber
from voxvibe.transcription.whisper_transcriber import WhisperTranscriber
from voxvibe.event_bus import get_event_bus, TranscriptEvent, TranscriptEventType, reset_event_bus
from voxvibe.audio_recorder import AudioRecorder

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class StreamingTestResults:
    """Container for streaming test results."""
    
    def __init__(self):
        self.partial_transcripts: List[Tuple[str, float]] = []
        self.final_transcripts: List[Tuple[str, float, float]] = []
        self.errors: List[str] = []
        self.latencies: List[float] = []
        self.start_time: Optional[float] = None
        self.end_time: Optional[float] = None
    
    def add_partial(self, text: str, timestamp: float):
        """Add a partial transcript result."""
        self.partial_transcripts.append((text, timestamp))
        if self.start_time is not None:
            latency = timestamp - self.start_time
            self.latencies.append(latency)
        logger.info(f"Partial transcript: {text} (latency: {latency:.3f}s)")
    
    def add_final(self, text: str, start_time: float, end_time: float):
        """Add a final transcript result."""
        self.final_transcripts.append((text, start_time, end_time))
        if self.start_time is not None:
            latency = end_time - self.start_time
            self.latencies.append(latency)
        logger.info(f"Final transcript: {text} (latency: {latency:.3f}s)")
    
    def add_error(self, error: str):
        """Add an error."""
        self.errors.append(error)
        logger.error(f"Transcription error: {error}")
    
    def get_average_latency(self) -> float:
        """Get average latency in seconds."""
        return sum(self.latencies) / len(self.latencies) if self.latencies else 0.0
    
    def get_max_latency(self) -> float:
        """Get maximum latency in seconds."""
        return max(self.latencies) if self.latencies else 0.0
    
    def get_total_duration(self) -> float:
        """Get total test duration in seconds."""
        if self.start_time and self.end_time:
            return self.end_time - self.start_time
        return 0.0


def create_test_config(streaming_enabled: bool = True) -> VoxVibeConfig:
    """Create a test configuration."""
    faster_whisper_config = FasterWhisperConfig(
        model="tiny",  # Use tiny model for faster testing
        language="en",
        device="cpu",
        compute_type="int8"
    )
    
    streaming_config = StreamingConfig(
        enabled=streaming_enabled,
        chunk_size=0.32,
        overlap_size=0.16,
        max_window_size=10.0,
        min_speech_length=0.5,
        use_vad=True,
        emit_partial=True
    )
    
    transcription_config = TranscriptionConfig(
        backend="streaming" if streaming_enabled else "faster-whisper",
        faster_whisper=faster_whisper_config,
        streaming=streaming_config
    )
    
    config = VoxVibeConfig()
    config.transcription = transcription_config
    return config


def generate_test_audio(duration: float = 5.0, sample_rate: int = 16000, frequency: float = 440.0) -> np.ndarray:
    """Generate test audio data (sine wave)."""
    samples = int(duration * sample_rate)
    t = np.linspace(0, duration, samples, False)
    # Create a sine wave with some amplitude modulation to simulate speech-like characteristics
    amplitude = 0.3 * (1 + 0.3 * np.sin(2 * np.pi * 0.5 * t))  # Slow amplitude modulation
    audio = amplitude * np.sin(2 * np.pi * frequency * t)
    return audio.astype(np.float32)


def load_test_audio_file(file_path: str) -> Optional[np.ndarray]:
    """Load audio from a WAV file."""
    try:
        with wave.open(file_path, 'rb') as wav_file:
            frames = wav_file.readframes(-1)
            audio = np.frombuffer(frames, dtype=np.int16)
            # Convert to float32 and normalize
            audio = audio.astype(np.float32) / 32768.0
            return audio
    except Exception as e:
        logger.error(f"Failed to load audio file {file_path}: {e}")
        return None


def test_streaming_transcription(config: VoxVibeConfig, audio_data: np.ndarray) -> StreamingTestResults:
    """Test streaming transcription with audio data."""
    logger.info("Testing streaming transcription...")
    
    # Reset event bus for clean test
    reset_event_bus()
    event_bus = get_event_bus()
    
    # Create results container
    results = StreamingTestResults()
    
    # Connect to event bus
    event_bus.partial_transcript.connect(results.add_partial)
    event_bus.final_transcript.connect(results.add_final)
    event_bus.transcription_error.connect(results.add_error)
    
    try:
        # Create streaming transcriber
        transcriber = StreamingTranscriber(config.transcription)
        
        # Start streaming
        results.start_time = time.time()
        transcriber.start_streaming()
        
        # Simulate real-time audio chunks
        chunk_size = int(config.transcription.streaming.chunk_size * 16000)  # 320ms chunks
        total_chunks = len(audio_data) // chunk_size
        
        logger.info(f"Processing {total_chunks} chunks of {chunk_size} samples each")
        
        for i in range(total_chunks):
            start_idx = i * chunk_size
            end_idx = min(start_idx + chunk_size, len(audio_data))
            chunk = audio_data[start_idx:end_idx]
            
            # Insert chunk for processing
            transcriber.insert_audio_chunk(chunk)
            
            # Simulate real-time delay
            time.sleep(config.transcription.streaming.chunk_size)
        
        # Wait a bit for final processing
        time.sleep(1.0)
        
        # Stop streaming
        transcriber.stop_streaming()
        results.end_time = time.time()
        
    except Exception as e:
        logger.exception(f"Error in streaming test: {e}")
        results.add_error(str(e))
    
    return results


def test_batch_transcription(config: VoxVibeConfig, audio_data: np.ndarray) -> Tuple[str, float]:
    """Test batch transcription for comparison."""
    logger.info("Testing batch transcription...")
    
    try:
        # Create batch transcriber
        transcriber = WhisperTranscriber(config.transcription)
        
        # Measure transcription time
        start_time = time.time()
        result = transcriber.transcribe(audio_data)
        end_time = time.time()
        
        latency = end_time - start_time
        logger.info(f"Batch transcription completed in {latency:.3f}s: {result}")
        
        return result or "", latency
        
    except Exception as e:
        logger.exception(f"Error in batch transcription: {e}")
        return "", 0.0


def run_performance_test(audio_duration: float = 10.0, iterations: int = 3):
    """Run performance comparison tests."""
    logger.info(f"Running performance test with {audio_duration}s audio, {iterations} iterations")
    
    streaming_latencies = []
    batch_latencies = []
    
    for i in range(iterations):
        logger.info(f"Iteration {i + 1}/{iterations}")
        
        # Generate test audio
        test_audio = generate_test_audio(duration=audio_duration)
        
        # Test streaming
        streaming_config = create_test_config(streaming_enabled=True)
        streaming_results = test_streaming_transcription(streaming_config, test_audio)
        
        if streaming_results.latencies:
            avg_streaming_latency = streaming_results.get_average_latency()
            streaming_latencies.append(avg_streaming_latency)
            logger.info(f"Streaming avg latency: {avg_streaming_latency:.3f}s")
        
        # Test batch
        batch_config = create_test_config(streaming_enabled=False)
        _, batch_latency = test_batch_transcription(batch_config, test_audio)
        batch_latencies.append(batch_latency)
        
        time.sleep(2)  # Cool down between iterations
    
    # Calculate averages
    avg_streaming = sum(streaming_latencies) / len(streaming_latencies) if streaming_latencies else 0
    avg_batch = sum(batch_latencies) / len(batch_latencies) if batch_latencies else 0
    
    logger.info("=" * 60)
    logger.info("PERFORMANCE TEST RESULTS")
    logger.info("=" * 60)
    logger.info(f"Audio duration: {audio_duration}s")
    logger.info(f"Iterations: {iterations}")
    logger.info(f"Average streaming latency: {avg_streaming:.3f}s")
    logger.info(f"Average batch latency: {avg_batch:.3f}s")
    
    if avg_streaming > 0:
        improvement = ((avg_batch - avg_streaming) / avg_batch) * 100
        logger.info(f"Latency improvement: {improvement:.1f}%")
        
        # Check latency requirement (≤500ms)
        latency_requirement_met = avg_streaming <= 0.5
        logger.info(f"≤500ms latency requirement: {'✓ PASSED' if latency_requirement_met else '✗ FAILED'}")
    
    logger.info("=" * 60)


def test_event_bus():
    """Test event bus functionality."""
    logger.info("Testing event bus functionality...")
    
    reset_event_bus()
    event_bus = get_event_bus()
    
    received_events = []
    
    def event_handler(event):
        received_events.append(event)
    
    # Subscribe to events
    event_bus.subscribe(TranscriptEventType.PARTIAL, event_handler)
    event_bus.subscribe(TranscriptEventType.FINAL, event_handler)
    
    # Emit test events
    event_bus.emit_partial_transcript("test partial", time.time())
    event_bus.emit_final_transcript("test final", time.time() - 1, time.time())
    
    # Check results
    assert len(received_events) == 2, f"Expected 2 events, got {len(received_events)}"
    assert received_events[0].event_type == TranscriptEventType.PARTIAL
    assert received_events[1].event_type == TranscriptEventType.FINAL
    
    logger.info("✓ Event bus test passed")


def main():
    """Main test function."""
    parser = argparse.ArgumentParser(description="Test VoxVibe streaming transcription")
    parser.add_argument("--audio-file", help="Path to test audio file (WAV format)")
    parser.add_argument("--duration", type=float, default=5.0, help="Test audio duration (seconds)")
    parser.add_argument("--iterations", type=int, default=3, help="Number of test iterations")
    parser.add_argument("--performance", action="store_true", help="Run performance comparison test")
    parser.add_argument("--event-bus", action="store_true", help="Test event bus functionality")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose logging")
    
    args = parser.parse_args()
    
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    try:
        # Test event bus
        if args.event_bus:
            test_event_bus()
            return
        
        # Run performance test
        if args.performance:
            run_performance_test(args.duration, args.iterations)
            return
        
        # Single streaming test
        if args.audio_file:
            audio_data = load_test_audio_file(args.audio_file)
            if audio_data is None:
                return
        else:
            logger.info(f"Generating {args.duration}s test audio...")
            audio_data = generate_test_audio(duration=args.duration)
        
        # Test streaming transcription
        config = create_test_config(streaming_enabled=True)
        results = test_streaming_transcription(config, audio_data)
        
        # Print results
        logger.info("=" * 60)
        logger.info("STREAMING TEST RESULTS")
        logger.info("=" * 60)
        logger.info(f"Partial transcripts: {len(results.partial_transcripts)}")
        logger.info(f"Final transcripts: {len(results.final_transcripts)}")
        logger.info(f"Errors: {len(results.errors)}")
        logger.info(f"Average latency: {results.get_average_latency():.3f}s")
        logger.info(f"Max latency: {results.get_max_latency():.3f}s")
        logger.info(f"Total duration: {results.get_total_duration():.3f}s")
        
        # Check requirements
        latency_ok = results.get_average_latency() <= 0.5
        logger.info(f"≤500ms latency requirement: {'✓ PASSED' if latency_ok else '✗ FAILED'}")
        
        if results.final_transcripts:
            logger.info("Final transcripts:")
            for text, start_time, end_time in results.final_transcripts:
                logger.info(f"  - {text} ({start_time:.2f}s - {end_time:.2f}s)")
        
        if results.errors:
            logger.error("Errors encountered:")
            for error in results.errors:
                logger.error(f"  - {error}")
        
    except Exception as e:
        logger.exception(f"Test failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()