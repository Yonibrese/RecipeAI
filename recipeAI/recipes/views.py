import json
import os
from pathlib import Path

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from django.core.exceptions import PermissionDenied
from django.forms import inlineformset_factory
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.text import slugify
import weasyprint

from . import filters, forms, models
from .ai_services import generate_ai_recipe, professionalize_instructions

def signup_view(request):
    if request.method == 'POST':
        form = UserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect('recipe_list')  # Redirect to a home page or dashboard after signup
    else:
        form = UserCreationForm()
    return render(request, 'registration/signup.html', {'form': form})

def login_view(request):
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            return redirect('recipe_list')  # Redirect to a home page or dashboard after login
        else:
            messages.error(request, "Invalid username or password. Please try again.")
    else:
        form = AuthenticationForm()
    return render(request, 'registration/login.html', {'form': form})

def logout_view(request):
    if request.method == 'POST':
        logout(request)
        return redirect('recipe_list')
    
    # Fallback for standard links
    logout(request)
    return redirect('login')

# Recipe views
def recipe_list(request):
   queryset = models.Recipe.objects.all().order_by('category__name', 'title')
   filter = filters.RecipeFilter(request.GET, queryset=queryset)
   
   return render(request, 'recipes/recipe_list.html', {'filter': filter})

def recipe_detail(request, pk):
    recipe = get_object_or_404(models.Recipe, pk=pk)
    return render(request, 'recipes/recipe_detail.html', {'recipe': recipe})


@login_required(login_url='login')
def recipe_pdf(request, pk):
    """Render a recipe detail page as a downloadable PDF document."""
    recipe = get_object_or_404(
        models.Recipe.objects.select_related('author', 'category').prefetch_related(
            'recipeingredient_set__ingredient'
        ),
        pk=pk,
    )

    image_uri = None
    if recipe.image:
        try:
            image_path = recipe.image.path
            if os.path.exists(image_path):
                image_uri = Path(image_path).as_uri()
        except (ValueError, NotImplementedError):
            image_uri = None

    html_string = render_to_string(
        'recipes/recipe_pdf.html',
        {'recipe': recipe, 'image_uri': image_uri},
        request=request,
    )
    pdf_bytes = weasyprint.HTML(string=html_string).write_pdf()

    filename = f"{slugify(recipe.title) or f'recipe-{recipe.pk}'}.pdf"
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response

@login_required
def recipe_create(request):
    if request.method == 'POST':
        form = forms.recipeForm(request.POST, request.FILES)
        formset = forms.recipeIngredientFormSet(request.POST)

        if form.is_valid() and formset.is_valid():
            recipe = form.save(commit=False)
            recipe.author = request.user
            recipe.save()
            formset.instance = recipe
            formset.save()

            if 'draft_recipe' in request.session:
                del request.session['draft_recipe']

            return redirect('recipe_detail', pk=recipe.pk)
    else:
        draft = request.session.get('draft_recipe')
        if draft:
            form = forms.recipeForm(initial={
                'title': draft.get('title', ''),
                'description': draft.get('description', ''),
                'category': draft.get('category', ''),
                'instructions': draft.get('instructions', '')
            })

            initial_ingredients = []

            for ing in draft.get('ingredients', []):
                initial_ingredients.append({
                    'ingredient': ing.get('name', '').strip().title(),
                    'quantity': ing.get('quantity', ''),
                    'unit': ing.get('unit', '')
                })
            
            DynamicIngredientFormSet = inlineformset_factory(
                models.Recipe, 
                models.RecipeIngredient,
                form=forms.RecipeIngredientForm,
                extra=len(initial_ingredients), 
                can_delete=True
                )
            
            formset = DynamicIngredientFormSet(initial=initial_ingredients)
        else:
            form = forms.recipeForm()
            formset = forms.recipeIngredientFormSet()
        context = {
            'form': form,
            'formset': formset,
            'categories': models.Category.objects.all()
        }
    return render(request, 'recipes/recipe_form.html', context)

@login_required
def recipe_edit(request, pk):
    recipe = get_object_or_404(models.Recipe, pk=pk)
    if recipe.author != request.user:
        raise PermissionDenied("You do not have permission to edit this recipe.")
    
    if request.method == 'POST':
        form = forms.recipeForm(request.POST, request.FILES, instance=recipe)
        formset = forms.recipeIngredientFormSet(request.POST, instance=recipe)
        if form.is_valid() and formset.is_valid():
            form.save()
            formset.save()
            
            return redirect('recipe_detail', pk=recipe.pk)
    else:
        form = forms.recipeForm(instance=recipe)
        formset = forms.recipeIngredientFormSet(instance=recipe)
    context= {
        'form': form,
        'formset': formset,
        'recipe': recipe,
        'categories': models.Category.objects.all()
    }

    return render(request, 'recipes/recipe_form.html', context)

# Delete View
@login_required
def recipe_delete(request, pk):
    recipe = get_object_or_404(models.Recipe, pk=pk)
    if recipe.author != request.user:
        raise PermissionDenied("You do not have permission to delete this recipe.")
    
    if request.method == 'POST':
        recipe.delete()
        messages.success(request, "Recipe deleted successfully.")
        return redirect('recipe_list')
    return redirect('recipe_list')

# AI Views
@login_required
def ai_recipe_generator(request):
    if request.method == "POST":
        pantry_input = request.POST.get("pantry_input")

        if not pantry_input:
            messages.error(request, "Please type some ingredients first!")
            return redirect("generate_recipe")
        # This will send the API request to gemini and return a structured dictionary with the recipe data
        ai_data = generate_ai_recipe(pantry_input)

        if ai_data:
            request.session['draft_recipe'] = ai_data
            messages.success(request, "AI recipe drafted! Please review, edit, and save.")
            return redirect("recipe_create")
        else:
            messages.error(request, "Failed to communicate with AI. Please try again.")

    return render(request, "recipes/generate_recipe.html")

@login_required
def enhance_instructions(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            raw_text = data.get('text','')
            if not raw_text:
                return JsonResponse({'error': 'No text provided'}, status=400)
            enhanced_text = professionalize_instructions(raw_text)
            if enhanced_text:
                return JsonResponse({'success': True, 'enhanced_text': enhanced_text})
            else:
                return JsonResponse({'error': 'AI failed to process the request'}, status=500)
        except json.JSONDecodeError:
            return JsonResponse({'error': 'Invalid request data'}, status=400)
    return JsonResponse({'error': 'Invalid request method'}, status=405)