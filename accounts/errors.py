from django.http import JsonResponse
from django.views.defaults import page_not_found
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler


class Problem(APIException):
    def __init__(self, status, code, message, fields=None, meta=None):
        self.status_code = status
        self.detail = {"code": code, "message": message, "field_errors": fields or {}, "meta": meta or {}}


def api_exception(exc, context):
    response = exception_handler(exc, context)
    if response is None or isinstance(exc, Problem):
        return response
    fields = {}
    if isinstance(exc, ValidationError) and isinstance(exc.detail, dict):
        fields = exc.detail
    defaults = {
        400: ("VALIDATION_ERROR", "Vui lòng kiểm tra dữ liệu đã nhập."),
        401: ("UNAUTHORIZED", "Vui lòng đăng nhập để tiếp tục."),
        403: ("FORBIDDEN", "Yêu cầu bị từ chối. Hãy kiểm tra quyền hoặc tải lại trang để làm mới CSRF."),
        404: ("NOT_FOUND", "Không tìm thấy tài nguyên."),
        405: ("VALIDATION_ERROR", "Phương thức không được hỗ trợ."),
        415: ("VALIDATION_ERROR", "Vui lòng gửi dữ liệu JSON."),
    }
    code, message = defaults.get(response.status_code, ("SERVER_ERROR", "Yêu cầu không thành công."))
    response.data = {"code": code, "message": message, "field_errors": fields, "meta": {}}
    return response

def route_not_found(request, exception):
    if request.path.startswith("/api/v1/"):
        return JsonResponse({"code": "NOT_FOUND", "message": "Không tìm thấy tài nguyên.",
                             "field_errors": {}, "meta": {}}, status=404)
    return page_not_found(request, exception)
