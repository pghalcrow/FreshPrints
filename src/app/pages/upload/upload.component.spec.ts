import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { of, throwError } from 'rxjs';

import { UploadComponent } from './upload.component';

describe('UploadComponent', () => {
  let component: UploadComponent;
  let fixture: ComponentFixture<UploadComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [UploadComponent]
    })
    .compileComponents();

    fixture = TestBed.createComponent(UploadComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  describe('when the server refuses an upload', () => {
    let captcha: { execute: jasmine.Spy; reset: jasmine.Spy };
    let post: jasmine.Spy;

    beforeEach(() => {
      Object.assign(component, {
        firstName: 'A', lastName: 'B', company: 'Co', email: 'a@b.com', phone: '(619) 555-0100',
        quantity: '500', size: '4x6', selectedFile: new File(['x'], 'art.pdf', { type: 'application/pdf' })
      });
      captcha = {
        execute: jasmine.createSpy('execute').and.callFake(() => {
          if (captcha.execute.calls.count() > 5) throw new Error('retry loop');
          component.onCaptchaResolved('token');
        }),
        reset: jasmine.createSpy('reset').and.callFake(() => component.onCaptchaResolved(null))
      };
      component.recaptcha = captcha as any;
      const http = (component as any).http as HttpClient;
      post = spyOn(http, 'post');
      spyOn(http, 'put').and.returnValue(of(null) as any);
    });

    const submit = () => component.onSubmit(new Event('submit'));
    const refuse = (status: number) => throwError(() => new HttpErrorResponse({ status }));

    it('retries a failed captcha once, then shows an error', () => {
      post.and.returnValue(refuse(403));
      submit();
      expect(post).toHaveBeenCalledTimes(2);
      expect(component.statusIsError).toBeTrue();
      expect(component.isUploading).toBeFalse();

      submit(); // a fresh submission gets its own retry
      expect(post).toHaveBeenCalledTimes(4);
    });

    it('does not retry refused details', () => {
      post.and.returnValue(refuse(400));
      submit();
      expect(post).toHaveBeenCalledTimes(1);
      expect(component.statusIsError).toBeTrue();
    });

    it('completes when the retry succeeds', () => {
      post.and.returnValues(refuse(403), of({ uploadUrl: 'https://signed', fileKey: 'k' }));
      submit();
      expect(component.uploadComplete).toBeTrue();
      expect(post.calls.mostRecent().args[1].extraNotes).toBe('');
    });
  });
});
