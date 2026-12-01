# Official AWS image: contains the Lambda runtime that calls our handler
FROM public.ecr.aws/lambda/python:3.13

# Dependencies first: this layer is cached while requirements.txt does not change
COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt

COPY handler.py extractors.py pdf_text.py ${LAMBDA_TASK_ROOT}/

# file handler.py, function handler
CMD ["handler.handler"]
