from django.urls import include, path

from accounts import views as accounts

urlpatterns = [
    path("", accounts.home, name="home"),
    path("login/", accounts.LoginView.as_view(), name="login"),
    path("logout/", accounts.LogoutView.as_view(), name="logout"),
    path("password/", accounts.PasswordChangeView.as_view(), name="password_change"),
    path("welcome/<uidb64>/<token>/", accounts.PasswordSetupView.as_view(), name="password_setup"),
    path("reminders/", accounts.reminders, name="reminders"),
    path("search/", accounts.quick_search, name="quick_search"),
    path("manage/", include("panel.urls")),
    path("my/", include("workspace.urls")),
]
