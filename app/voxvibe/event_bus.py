"""Event bus system for real-time transcript events."""

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, List, Optional
from PyQt6.QtCore import QObject, pyqtSignal

logger = logging.getLogger(__name__)


class TranscriptEventType(Enum):
    """Types of transcript events."""
    PARTIAL = "partial"  # Incremental transcript while speaking
    FINAL = "final"      # Final transcript after speech ends
    ERROR = "error"      # Transcription error


@dataclass
class TranscriptEvent:
    """Event containing transcript data."""
    event_type: TranscriptEventType
    text: str
    timestamp: float
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    confidence: Optional[float] = None
    is_final: bool = False
    error: Optional[str] = None


class EventBus(QObject):
    """
    Global event bus for managing transcript events.
    
    This provides a centralized way to emit and subscribe to real-time
    transcript events during streaming transcription.
    """
    
    # Qt signals for transcript events
    transcript_event = pyqtSignal(TranscriptEvent)
    partial_transcript = pyqtSignal(str, float)  # text, timestamp
    final_transcript = pyqtSignal(str, float, float)  # text, start_time, end_time
    transcription_error = pyqtSignal(str)  # error message
    
    def __init__(self):
        super().__init__()
        self._subscribers: Dict[TranscriptEventType, List[Callable]] = {
            TranscriptEventType.PARTIAL: [],
            TranscriptEventType.FINAL: [],
            TranscriptEventType.ERROR: []
        }
        logger.info("EventBus initialized")
    
    def subscribe(self, event_type: TranscriptEventType, callback: Callable[[TranscriptEvent], None]):
        """
        Subscribe to transcript events.
        
        Args:
            event_type: Type of events to subscribe to
            callback: Function to call when event occurs
        """
        if event_type not in self._subscribers:
            self._subscribers[event_type] = []
        self._subscribers[event_type].append(callback)
        logger.debug(f"Subscribed to {event_type.value} events")
    
    def unsubscribe(self, event_type: TranscriptEventType, callback: Callable[[TranscriptEvent], None]):
        """
        Unsubscribe from transcript events.
        
        Args:
            event_type: Type of events to unsubscribe from
            callback: Function to remove from subscribers
        """
        if event_type in self._subscribers and callback in self._subscribers[event_type]:
            self._subscribers[event_type].remove(callback)
            logger.debug(f"Unsubscribed from {event_type.value} events")
    
    def emit_event(self, event: TranscriptEvent):
        """
        Emit a transcript event.
        
        Args:
            event: The transcript event to emit
        """
        # Emit Qt signal for UI updates
        self.transcript_event.emit(event)
        
        # Emit specific signals
        if event.event_type == TranscriptEventType.PARTIAL:
            self.partial_transcript.emit(event.text, event.timestamp)
        elif event.event_type == TranscriptEventType.FINAL:
            self.final_transcript.emit(event.text, event.start_time or 0, event.end_time or 0)
        elif event.event_type == TranscriptEventType.ERROR:
            self.transcription_error.emit(event.error or "Unknown error")
        
        # Call registered callbacks
        if event.event_type in self._subscribers:
            for callback in self._subscribers[event.event_type]:
                try:
                    callback(event)
                except Exception as e:
                    logger.exception(f"Error in event callback: {e}")
        
        logger.debug(f"Emitted {event.event_type.value} event: {event.text[:50]}...")
    
    def emit_partial_transcript(self, text: str, timestamp: float, confidence: Optional[float] = None):
        """
        Emit a partial transcript event.
        
        Args:
            text: Partial transcript text
            timestamp: Event timestamp
            confidence: Optional confidence score
        """
        event = TranscriptEvent(
            event_type=TranscriptEventType.PARTIAL,
            text=text,
            timestamp=timestamp,
            confidence=confidence,
            is_final=False
        )
        self.emit_event(event)
    
    def emit_final_transcript(self, text: str, start_time: float, end_time: float, confidence: Optional[float] = None):
        """
        Emit a final transcript event.
        
        Args:
            text: Final transcript text
            start_time: Speech start time
            end_time: Speech end time
            confidence: Optional confidence score
        """
        event = TranscriptEvent(
            event_type=TranscriptEventType.FINAL,
            text=text,
            timestamp=end_time,
            start_time=start_time,
            end_time=end_time,
            confidence=confidence,
            is_final=True
        )
        self.emit_event(event)
    
    def emit_error(self, error_message: str, timestamp: float):
        """
        Emit a transcription error event.
        
        Args:
            error_message: Error description
            timestamp: Event timestamp
        """
        event = TranscriptEvent(
            event_type=TranscriptEventType.ERROR,
            text="",
            timestamp=timestamp,
            error=error_message,
            is_final=True
        )
        self.emit_event(event)


# Global event bus instance
_global_event_bus: Optional[EventBus] = None


def get_event_bus() -> EventBus:
    """
    Get the global event bus instance.
    
    Returns:
        The global EventBus instance
    """
    global _global_event_bus
    if _global_event_bus is None:
        _global_event_bus = EventBus()
    return _global_event_bus


def reset_event_bus():
    """Reset the global event bus (mainly for testing)."""
    global _global_event_bus
    _global_event_bus = None