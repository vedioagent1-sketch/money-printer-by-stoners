"""Compatibility entry points for existing pipelines and saved stage names."""
import subprocess as subprocess

from sections.engine.context import (
    Ctx as Ctx,
    Hold as Hold,
    Rewind as Rewind,
    Skip as Skip,
    _tail as _tail,
)
from sections.edit.run import (
    effective_job as effective_job,
    render as render,
)
from sections.publish.run import (
    STOCK as STOCK,
    UPLOAD_TIMEOUT as UPLOAD_TIMEOUT,
    package as package,
    publish_time as publish_time,
    extra_schedule as extra_schedule,
    posted_extras_today as posted_extras_today,
    upload as _upload,
)
from sections.review.run import (
    check_render as check_render,
)
from sections.tiktok.run import (
    package_tiktok as package_tiktok,
    _translit as _translit,
    translate as translate,
    tiktok_schedule as tiktok_schedule,
)
from sections.voice.run import (
    voice as voice,
)
from sections.writing.run import (
    write_day as write_day,
    order as order,
)
from studio import (
    legacy as legacy,
)
from studio.limits import (
    LimitError as LimitError,
    is_limit as is_limit,
    raise_if_limit as raise_if_limit,
)
from studio.resources import (
    Wait as Wait,
    is_wait as is_wait,
)


def upload(ctx):
    return _upload(ctx, schedule=publish_time)
