# Official AWS image: contains the Lambda runtime that calls our handler
FROM public.ecr.aws/lambda/python:3.13

# Dependencies first: this layer is cached while requirements.txt does not change
COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt

# Only what the function needs: the local tools (cli.py, evaluate.py) stay out of the image.
# The files keep their package, because they import each other with relative imports.
COPY __init__.py handler.py generator.py llm.py openai_client.py prompt.py schema.py ${LAMBDA_TASK_ROOT}/llm_worker/

# package llm_worker, file handler.py, function handler
CMD ["llm_worker.handler.handler"]
