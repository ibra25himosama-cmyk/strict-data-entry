import quality_round4 as prior
from PIL import Image,ImageOps
def assess(image):
 x=prior.features(image);r=prior.assess(image)
 im=ImageOps.exif_transpose(image).convert('RGBA');bg=Image.new('RGBA',im.size,'white');bg.alpha_composite(im);lo,hi=bg.convert('L').getextrema()
 if hi==lo:return dict(r,candidate='blank',score=None,recommendation='Verify page content; rescan if unexpectedly uniform',review_reason='uniform_image')
 if r['score']<.75:return dict(r,candidate='uncertain',recommendation='Inspect original and compare OCR alternatives',review_reason='low_model_score')
 return dict(r,review_reason=None)
