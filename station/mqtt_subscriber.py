"""
MQTT subscriber for weather station data collection.
"""
import json
import logging
import uuid
from typing import Callable, Optional

import paho.mqtt.client as mqtt

from station.database import WeatherDatabase

DEFAULT_TOPIC = "backacres/house/weatherstation/#"


class WeatherMQTTSubscriber:
    """MQTT subscriber for weather station data.

    With ``client_id`` set, the subscriber uses a persistent session
    (clean_session=False): the broker keeps the subscription and queues messages
    while the client is offline, and delivers them on reconnect. Only one process
    may use a given client_id; a second one kicks the first off the broker and
    takes its queued messages. Without ``client_id``, a random id and a clean
    session are used (nothing is queued), which is the safe choice for tests.
    """

    def __init__(self, host: str = "localhost", port: int = 1883,
                 db_path: str = "/deepsink1/weatherstation/data/weather_data.db",
                 client_id: Optional[str] = None, topic: str = DEFAULT_TOPIC, qos: int = 1):
        self.host = host
        self.port = port
        self.topic = topic
        self.qos = qos
        self.persistent = client_id is not None
        self.client_id = client_id or f"weatherstation-{uuid.uuid4().hex[:8]}"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=self.client_id,
                                  clean_session=not self.persistent)
        self.database = WeatherDatabase(db_path)
        self.running = False
        self.data_callback: Optional[Callable] = None

        # Configure MQTT client
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.on_disconnect = self._on_disconnect

        self.logger = logging.getLogger(__name__)

    def set_data_callback(self, callback: Callable) -> None:
        """Set callback function to be called when new data arrives."""
        self.data_callback = callback

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        """Callback for when the client receives a CONNACK response from the server."""
        if reason_code.is_failure:
            self.logger.error(f"Failed to connect to MQTT broker: {reason_code}")
            return
        self.logger.info(f"Connected to MQTT broker as {self.client_id} "
                         f"(persistent={self.persistent}, session_present={flags.session_present})")
        # Re-subscribing is harmless when the broker already holds the subscription
        client.subscribe(self.topic, qos=self.qos)
        self.logger.info(f"Subscribed to {self.topic} (qos {self.qos})")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        """Callback for when the client disconnects from the server."""
        if reason_code.is_failure:
            self.logger.warning(f"Unexpected disconnection from MQTT broker: {reason_code}")
        else:
            self.logger.info("Disconnected from MQTT broker")

    def _on_message(self, client, userdata, msg):
        """Callback for when a PUBLISH message is received from the server."""
        try:
            topic = msg.topic
            data = json.loads(msg.payload.decode('utf-8'))
            self.logger.debug(f"Received {topic} (qos {msg.qos}, retain {msg.retain}): {data}")

            # Store data in database based on topic
            if "weathermeters" in topic:
                self.database.insert_weather_data(data)
            elif "magneticfluxsensor" in topic:
                self.database.insert_magnetic_flux_data(data)

            # Call data callback if set (for real-time GUI updates)
            if self.data_callback:
                self.data_callback(topic, data)

        except json.JSONDecodeError as e:
            self.logger.error(f"Failed to parse JSON from {msg.topic}: {e}")
        except Exception as e:
            self.logger.error(f"Error processing message from {msg.topic}: {e}")

    def start(self) -> None:
        """Start the MQTT subscriber."""
        try:
            self.logger.info(f"Connecting to MQTT broker at {self.host}:{self.port}")
            self.client.connect(self.host, self.port, 60)
            self.running = True

            # Start the network loop in a separate thread
            self.client.loop_start()

        except Exception as e:
            self.logger.error(f"Failed to start MQTT subscriber: {e}")
            raise

    def stop(self) -> None:
        """Stop the MQTT subscriber."""
        self.logger.info("Stopping MQTT subscriber")
        self.running = False
        self.client.disconnect()
        self.client.loop_stop()

    def is_connected(self) -> bool:
        """Check if the MQTT client is connected."""
        return self.client.is_connected()


def main():
    """Main function for testing the MQTT subscriber (clean session, writes to --db)."""
    import argparse
    import time

    ap = argparse.ArgumentParser(description="Standalone MQTT subscriber (testing)")
    ap.add_argument("--db", required=True, help="scratch DB path (never the production DB)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG)
    subscriber = WeatherMQTTSubscriber(db_path=args.db)

    try:
        subscriber.start()
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down MQTT subscriber...")
        subscriber.stop()


if __name__ == "__main__":
    main()
