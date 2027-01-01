"""One process to preserve teaching checkpoints on a small container."""
import os
import secrets


if __name__ == "__main__":
    if not os.getenv("PAEG_SECRET_KEY"):
        os.environ["PAEG_SECRET_KEY"] = secrets.token_hex(48)
        print("Using an ephemeral session key. Sessions expire at container restart.", flush=True)
    os.environ.setdefault("PAEG_CORS_ORIGINS", "")
    from server import app, init_periodic_updater
    from services.material_bridge import install_material_plugin
    from waitress import serve
    install_material_plugin()
    init_periodic_updater()
    serve(app, host="0.0.0.0", port=int(os.environ.get("PORT", "7860")), threads=8,
          channel_timeout=300, clear_untrusted_proxy_headers=True)
