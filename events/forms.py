from django import forms

from .models import User


class SignupForm(forms.Form):
    first_name = forms.CharField(
        max_length=80,
        label="Prénom",
        widget=forms.TextInput(),
    )
    last_name = forms.CharField(
        max_length=80,
        label="Nom",
        widget=forms.TextInput(),
    )
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"placeholder": "vous@exemple.com"}),
    )
    password = forms.CharField(
        min_length=6,
        label="Mot de passe",
        widget=forms.PasswordInput(attrs={"placeholder": "••••••••"}),
    )
    password_confirm = forms.CharField(
        min_length=6,
        label="Confirmer le mot de passe",
        widget=forms.PasswordInput(attrs={"placeholder": "••••••••"}),
    )

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Un compte existe déjà avec cet email.")
        return email

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get("password")
        p2 = cleaned.get("password_confirm")
        if p1 and p2 and p1 != p2:
            self.add_error("password_confirm", "Les mots de passe ne correspondent pas.")
        return cleaned


class LoginForm(forms.Form):
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"placeholder": "vous@exemple.com"}),
    )
    password = forms.CharField(
        label="Mot de passe",
        widget=forms.PasswordInput(attrs={"placeholder": "••••••••"}),
    )
