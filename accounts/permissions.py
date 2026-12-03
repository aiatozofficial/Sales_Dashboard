"""Role checks for views. Login itself is enforced globally by LoginRequiredMiddleware."""
from functools import wraps

from django.core.exceptions import PermissionDenied


def _role_required(check):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not (request.user.is_authenticated and check(request.user)):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


admin_required = _role_required(lambda user: user.is_admin)
super_admin_required = _role_required(lambda user: user.is_super_admin)
employee_required = _role_required(lambda user: user.is_employee)
