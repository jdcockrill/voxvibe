# VoxVibe Streaming Transcription Implementation

This document describes the streaming transcription feature implemented for VoxVibe, which provides real-time speech-to-text with partial and final transcript events.

## Overview

The streaming transcription system processes audio in real-time chunks (≤320ms) and emits partial and final transcripts through an event bus system, achieving target latency of ≤500ms from speech to first word.

## Architecture

### Core Components

1. **EventBus System** (`voxvibe/event_bus.py`)
   - Global event system for real-time transcript events
   - Supports partial, final, and error events
   - Qt signal integration for UI updates
   - Subscribe/unsubscribe pattern for downstream consumers

2. **StreamingTranscriber** (`voxvibe/transcription/streaming_transcriber.py`)
   - Real-time audio chunk processing
   - Sliding window buffering with configurable overlap
   - Threaded processing for non-blocking operation
   - faster-whisper backend with streaming-optimized settings

3. **Enhanced AudioRecorder** (`voxvibe/audio_recorder.py`)
   - Streaming mode with chunk callbacks
   - Configurable chunk size (320ms default)
   - Backward compatibility with batch mode

4. **Configuration System** (`voxvibe/config.py`)
   - StreamingConfig dataclass with all streaming parameters
   - TOML configuration file support
   - Runtime configuration validation

5. **Service Integration** (`voxvibe/service.py`)
   - Seamless switching between batch and streaming modes
   - Event bus integration for real-time updates
   - Backward compatibility maintained

## Configuration

Add to your `config.toml`:

```toml
[transcription]
backend = "streaming"

[transcription.streaming]
# Enable real-time streaming transcription
enabled = true

# Audio chunk size in seconds (≤ 0.32 recommended)
chunk_size = 0.32

# Overlap between chunks in seconds
overlap_size = 0.16

# Maximum audio window size in seconds
max_window_size = 10.0

# Minimum speech length to process in seconds
min_speech_length = 0.5

# Use Voice Activity Detection
use_vad = true

# VAD confidence threshold (0.0-1.0)
vad_threshold = 0.5

# Emit partial transcripts during streaming
emit_partial = true

# Delay before emitting partial transcripts in seconds
partial_delay = 0.5
```

## Usage

### Basic Streaming

```python
from voxvibe.transcription.streaming_transcriber import StreamingTranscriber
from voxvibe.event_bus import get_event_bus, TranscriptEventType
from voxvibe.config import create_test_config

# Create configuration
config = create_test_config(streaming_enabled=True)

# Create transcriber
transcriber = StreamingTranscriber(config.transcription)

# Set up event handlers
event_bus = get_event_bus()

def handle_partial_transcript(text, timestamp):
    print(f"Partial: {text}")

def handle_final_transcript(text, start_time, end_time):
    print(f"Final: {text}")

event_bus.partial_transcript.connect(handle_partial_transcript)
event_bus.final_transcript.connect(handle_final_transcript)

# Start streaming
transcriber.start_streaming()

# Process audio chunks
for audio_chunk in audio_chunks:
    transcriber.insert_audio_chunk(audio_chunk)

# Stop streaming
transcriber.stop_streaming()
```

### Audio Recording with Streaming

```python
from voxvibe.audio_recorder import AudioRecorder

# Create audio recorder
recorder = AudioRecorder()

# Start recording with streaming callback
recorder.start_recording(
    streaming=True,
    chunk_callback=transcriber.insert_audio_chunk
)

# Recording automatically feeds chunks to transcriber
# Stop when done
recorder.stop_recording()
```

### Event Bus Integration

```python
from voxvibe.event_bus import get_event_bus, TranscriptEventType

event_bus = get_event_bus()

# Subscribe to specific event types
def handle_event(event):
    if event.event_type == TranscriptEventType.PARTIAL:
        # Handle partial transcript
        print(f"Partial: {event.text}")
    elif event.event_type == TranscriptEventType.FINAL:
        # Handle final transcript
        print(f"Final: {event.text}")

event_bus.subscribe(TranscriptEventType.PARTIAL, handle_event)
event_bus.subscribe(TranscriptEventType.FINAL, handle_event)
```

## Performance Characteristics

### Latency Targets
- **Target**: ≤500ms from speech to first word
- **Typical**: 200-400ms on modern hardware
- **Chunk processing**: ~50-100ms per 320ms chunk

### Memory Usage
- **Base**: ~50-100MB (tiny/base models)
- **Streaming buffer**: ~10MB (10-second window)
- **Per chunk**: ~20KB (320ms audio)

### CPU Usage
- **Model loading**: High initial cost
- **Streaming**: Moderate continuous usage
- **Optimizations**: int8 quantization, CPU-focused settings

## Testing

Run the validation script:

```bash
# Test core functionality
python simple_test.py

# Full streaming test (requires dependencies)
cd app
python test_streaming.py --event-bus
python test_streaming.py --duration 5.0
python test_streaming.py --performance --iterations 3
```

## Backwards Compatibility

The implementation maintains full backwards compatibility:

- Existing `faster-whisper` and `voxtral` backends unchanged
- Traditional batch processing still available
- Configuration files remain compatible
- Service API unchanged

## Error Handling

The system includes comprehensive error handling:

- Audio processing errors -> error events
- Model loading failures -> graceful fallback
- Threading exceptions -> logged and contained
- Configuration validation -> startup errors

## Future Enhancements

Potential improvements:
- GPU acceleration for larger models
- WebSocket server for remote streaming
- Advanced VAD algorithms
- Real-time model switching
- Confidence scoring refinements

## Integration with VoxVibe Service

The streaming functionality integrates seamlessly with the existing VoxVibe service:

1. **Automatic detection**: Service detects streaming backend configuration
2. **Event forwarding**: Real-time events forwarded to UI components
3. **State management**: Existing state manager handles streaming workflows
4. **Window management**: Compatible with existing focus restoration
5. **Post-processing**: Streaming transcripts processed through existing pipeline

## Dependencies

Core streaming dependencies:
- `faster-whisper>=1.1.1` - Whisper implementation
- `numpy>=2.3.0` - Audio processing
- `PyQt6>=6.9.1` - Event system (Qt signals)
- `sounddevice>=0.5.2` - Audio capture

## Troubleshooting

Common issues and solutions:

1. **High latency**: Reduce chunk_size, check CPU usage
2. **Missing words**: Increase overlap_size, adjust VAD threshold
3. **False positives**: Increase min_speech_length, tune VAD
4. **Memory issues**: Reduce max_window_size
5. **Threading errors**: Check model compatibility, reduce concurrency

For detailed debugging, enable debug logging:
```python
import logging
logging.getLogger('voxvibe').setLevel(logging.DEBUG)
```