import { beforeEach, describe, expect, it } from 'vitest';
import { installLocalizedValidity, validityMessage } from './arabicValidity';

function formWith(html: string) {
  document.body.innerHTML = `<form>${html}</form>`;
  return document.querySelector('form') as HTMLFormElement;
}

beforeEach(() => {
  document.body.innerHTML = '';
  localStorage.setItem('pharmacore_lang', 'ar');
  installLocalizedValidity();
});

describe('the browser validation bubble', () => {
  it('asks for a missing required field in Arabic, naming the field', () => {
    const form = formWith('<input required aria-label="العنوان" />');
    const input = form.querySelector('input') as HTMLInputElement;
    form.checkValidity(); // fires `invalid`, the moment the browser would speak
    expect(input.validationMessage).toBe('املا «العنوان» الأول.');
    expect(input.validationMessage).not.toMatch(/Please fill out/);
  });

  it('clears the message once the person types, so the field can be submitted', () => {
    const form = formWith('<input required aria-label="اسم العميل" />');
    const input = form.querySelector('input') as HTMLInputElement;
    form.checkValidity();
    expect(input.validationMessage).toContain('اسم العميل');
    input.value = 'أحمد';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    expect(input.validationMessage).toBe('');
    expect(form.checkValidity()).toBe(true);
  });

  it('says the right thing for the other failures too', () => {
    const form = formWith('<input type="email" aria-label="البريد" value="not-an-email" />');
    const input = form.querySelector('input') as HTMLInputElement;
    expect(validityMessage(input)).toBe('«البريد» مش بالشكل المطلوب.');
    expect(input.checkValidity()).toBe(false);
  });

  it('speaks English when the screen is English', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const form = formWith('<input required aria-label="Address" />');
    const input = form.querySelector('input') as HTMLInputElement;
    form.checkValidity();
    expect(input.validationMessage).toBe('Fill in "Address" first.');
  });
});
