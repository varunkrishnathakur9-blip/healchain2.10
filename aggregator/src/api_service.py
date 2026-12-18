# HealChain Aggregator - HTTP API Service
# HTTP wrapper for the aggregator to be called by backend

"""
HealChain Aggregator – HTTP API Service
=======================================

Provides HTTP API endpoints for the backend to trigger aggregation.
This service wraps the aggregator's main functionality in an HTTP interface.

Endpoints:
----------
POST /api/aggregate
    Trigger aggregation for a task
    Body: { taskID: str, aggregatorAddress: str }
    Returns: { success: bool, message: str }

GET /api/health
    Health check endpoint
    Returns: { status: "ok" }
"""

import os
import sys
import threading
import hmac
from flask import Flask, request, jsonify
from flask_cors import CORS

# Add src/ to Python path
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from utils.logging import setup_logging, get_logger
from main import HealChainAggregator
from backend_iface.receiver import BackendReceiver
from state.task_config import TaskKeyRegistry
from state.nife_v2_config import NifeV2TaskConfiguration

# Initialize logging
setup_logging(level=os.getenv("LOG_LEVEL", "INFO"))
logger = get_logger("api_service")

# Create Flask app
app = Flask(__name__)
CORS(app)  # Enable CORS for backend calls

# Store running aggregator instances
running_aggregators: dict[str, threading.Thread] = {}
_running_lock = threading.RLock()

# Set once during service startup. Task threads receive immutable config objects.
_task_key_registry: TaskKeyRegistry | None = None
_task_key_registry_lock = threading.Lock()

# Store error messages for debugging
aggregator_errors: dict[str, str] = {}


@app.route("/api/health", methods=["GET"])
def health_check():
    """Health check endpoint."""
    return jsonify({"status": "ok"})


def _authorized_internal_request() -> bool:
    expected = os.getenv("AGGREGATOR_INTERNAL_TOKEN", "")
    supplied = request.headers.get("Authorization", "")
    if supplied.lower().startswith("bearer "):
        supplied = supplied[7:]
    return bool(len(expected) >= 32 and supplied and hmac.compare_digest(expected, supplied))


@app.route("/api/public-keys", methods=["GET"])
def get_public_keys():
    """
    Get public keys for a task from its backend metadata.
    """
    task_id = (request.args.get("taskID") or request.args.get("task_id") or "").strip()
    if not task_id:
        return jsonify({"error": "taskID is required"}), 400
    task_keys = BackendReceiver(task_id).fetch_task_public_keys()
    if not task_keys:
        return jsonify({"error": "Task public keys are unavailable"}), 502
    return jsonify({
        "aggregatorPublicKey": task_keys.get("aggregatorPublicKey", ""),
        "tpPublicKey": task_keys.get("tpPublicKey", ""),
    })


def configure_task_key_registry(registry: TaskKeyRegistry | None) -> None:
    """Install the startup-loaded immutable credential registry."""
    global _task_key_registry
    if registry is not None and not isinstance(registry, TaskKeyRegistry):
        raise TypeError("registry must be a TaskKeyRegistry")
    with _task_key_registry_lock:
        if _task_key_registry is not None:
            raise RuntimeError("Task credential registry is already initialized")
        _task_key_registry = registry


def _task_configuration(task_id: str, selected_address: str):
    receiver = BackendReceiver(task_id)
    task_details = receiver.fetch_task_details()
    if not task_details:
        raise RuntimeError("Could not fetch task metadata from backend")
    protocol = task_details.get("protocolVersion", "nddfe_sparse_v1")
    if protocol == "nife_p256_coord_v2":
        descriptor = task_details.get("nifeV2Session")
        if not isinstance(descriptor, dict):
            raise RuntimeError("Task has no publisher-authorized NIFE v2 session")
        return NifeV2TaskConfiguration.from_environment(
            task_id=task_id,
            selected_address=selected_address,
            descriptor=descriptor,
        )
    if protocol != "nddfe_sparse_v1":
        raise RuntimeError("Task protocol is not supported by this aggregator")
    registry = _task_key_registry
    if registry is None:
        raise RuntimeError("Legacy aggregator credentials were not initialized at service startup")
    task_keys = receiver.fetch_task_public_keys()
    if not task_keys:
        raise RuntimeError("Could not fetch task public-key metadata from backend")
    return registry.for_task(task_id=task_id, selected_address=selected_address, public_keys=task_keys)


@app.route("/api/aggregate", methods=["POST"])
def trigger_aggregate():
    """
    Trigger aggregation for a task.
    
    Expected body:
    {
        "taskID": "task_001",
        "aggregatorAddress": "0x..."
    }
    """
    if not _authorized_internal_request():
        return jsonify({"success": False, "error": "Unauthorized internal service request"}), 401
    try:
        data = request.get_json()
        
        if not data:
            return jsonify({
                "success": False,
                "error": "Request body is required"
            }), 400
        
        task_id = data.get("taskID") or data.get("task_id")
        aggregator_address = data.get("aggregatorAddress") or data.get("aggregator_address")
        
        if not task_id:
            return jsonify({
                "success": False,
                "error": "taskID is required"
            }), 400
        
        if not aggregator_address:
            return jsonify({
                "success": False,
                "error": "aggregatorAddress is required"
            }), 400
        
        try:
            task_config = _task_configuration(str(task_id), str(aggregator_address))
        except Exception as e:
            logger.warning("[API] Task configuration validation failed: %s", e)
            return jsonify({"success": False, "error": str(e)}), 400
        
        # Start aggregator in a separate thread
        def run_aggregator():
            try:
                logger.info("[API] Starting aggregator for task %s", task_config.task_id)
                aggregator = HealChainAggregator(task_config)
                logger.info(f"[API] Aggregator instance created, calling run()")
                aggregator.run()
                logger.info("[API] Aggregator completed for task %s", task_config.task_id)
            except Exception as e:
                import traceback
                error_msg = f"{str(e)}\n{traceback.format_exc()}"
                logger.error("[API] Aggregator error for task %s: %s", task_config.task_id, e)
                with _running_lock:
                    aggregator_errors[task_config.task_id] = error_msg
            finally:
                with _running_lock:
                    if running_aggregators.get(task_config.task_id) is threading.current_thread():
                        del running_aggregators[task_config.task_id]
                logger.info("[API] Aggregator thread finished for task %s", task_config.task_id)

        thread = threading.Thread(target=run_aggregator, daemon=True)
        with _running_lock:
            if task_config.task_id in running_aggregators:
                return jsonify({
                    "success": False,
                    "error": f"Aggregator is already running for task {task_config.task_id}"
                }), 400
            aggregator_errors.pop(task_config.task_id, None)
            running_aggregators[task_config.task_id] = thread
            try:
                # Starting under the short registration lock makes reservation atomic.
                thread.start()
            except Exception:
                running_aggregators.pop(task_config.task_id, None)
                raise

        logger.info("[API] Aggregator started for task %s", task_config.task_id)
        
        return jsonify({
            "success": True,
            "message": f"Aggregation started for task {task_id}"
        })
        
    except Exception as e:
        logger.error(f"[API] Error in /api/aggregate: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@app.route("/api/status/<task_id>", methods=["GET"])
def get_status(task_id: str):
    """Get aggregator status for a task."""
    is_running = False
    thread_info = None

    with _running_lock:
        thread = running_aggregators.get(task_id)
        error = aggregator_errors.get(task_id)
    if thread:
        is_running = thread.is_alive()
        thread_info = {
            "exists": True,
            "is_alive": is_running,
            "name": thread.name
        }
    else:
        thread_info = {"exists": False}
    
    status_data = {
        "taskID": task_id,
        "running": is_running,
        "thread_info": thread_info
    }
    
    # Include error message if available
    if error:
        status_data["error"] = error
    
    if is_running:
        status_data["status"] = "AGGREGATING"
    else:
        status_data["status"] = "IDLE"
    
    logger.debug(f"[API] Status check for task {task_id}: running={is_running}, thread_info={thread_info}")
    
    return jsonify(status_data)


if __name__ == "__main__":
    if os.getenv("AGGREGATOR_KEYRING") or os.getenv("AGGREGATOR_SK"):
        configure_task_key_registry(TaskKeyRegistry.from_environment())
    else:
        configure_task_key_registry(None)
    port = int(os.getenv("AGGREGATOR_PORT", "5002"))
    host = os.getenv("AGGREGATOR_HOST", "0.0.0.0")
    
    logger.info(f"[API] Starting aggregator HTTP service on {host}:{port}")
    app.run(host=host, port=port, debug=False)
