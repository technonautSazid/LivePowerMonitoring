from django.http import HttpResponse
def accounts(request):
    return HttpResponse("This is the accounts page.")
def contact(request):
    return HttpResponse("Contact us at example@email.com")