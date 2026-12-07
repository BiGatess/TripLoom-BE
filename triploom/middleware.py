from django.conf import settings
from django.http import HttpResponseNotFound
from django.urls import reverse


class WebhookHostMiddleware:
    """Expose only the callback on the configured public tunnel, including rewritten hosts."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        public_host = settings.SEPAY_WEBHOOK_HOST
        if public_host:
            forwarded = request.headers.get("X-Forwarded-Host", "").split(",")
            hosts = [request.get_host(), *forwarded]
            if any(host.strip().lower().split(":")[0] == public_host for host in hosts):
                if request.path_info != reverse("sepay-webhook"):
                    return HttpResponseNotFound()
        return self.get_response(request)
