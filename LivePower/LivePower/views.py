from django.http import HttpResponse
from django.shortcuts import render
def home(request):
    #return HttpResponse("Contact us at example@email.com")
    return render(request, 'index.html')
