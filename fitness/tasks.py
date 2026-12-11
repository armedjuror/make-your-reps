from celery import shared_task


@shared_task
def roll_over_programs():
    """Build the next block for every plan whose block has ended (fitness.levels.roll_over is idempotent)."""
    from fitness.levels import roll_over
    from fitness.models import Program, ProgramStatus
    rolled = 0
    for user_id in Program.objects.filter(status=ProgramStatus.ACTIVE).values_list('user_id', flat=True).distinct():
        try:
            rolled += bool(roll_over(user_id))
        except Exception:
            continue
    return f'Rolled over {rolled} plans.'
