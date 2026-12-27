from django.urls import reverse

from notifications.services import notify


def tell_migrant(application, kind, message):
    notify(application.migrant.user, kind, message, link=reverse("jobs:applications"))


def tell_contractor(application, kind, message):
    user = application.vacancy.contractor_application.contractor.user
    notify(user, kind, message, link=reverse("jobs:applicants", args=[application.vacancy_id]))
