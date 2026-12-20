from celery import shared_task


@shared_task
def heartbeat_sweep():
    """Stale extension connections → disconnected (habit paused); long-disconnected → archived."""
    from prep.lifecycle import heartbeat_sweep as sweep
    return sweep()
