import asyncio
import json

import boto3

from app.config import AWS_REGION, SQS_ENDPOINT_URL, SQS_QUEUE_URL


def criar_filas_locais(sqs) -> str:
    dlq_url = sqs.create_queue(
        QueueName="entrada-dlq.fifo",
        Attributes={"FifoQueue": "true"},
    )["QueueUrl"]

    dlq_arn = sqs.get_queue_attributes(
        QueueUrl=dlq_url,
        AttributeNames=["QueueArn"],
    )["Attributes"]["QueueArn"]

    return sqs.create_queue(
        QueueName="entrada.fifo",
        Attributes={
            "FifoQueue": "true",
            "VisibilityTimeout": "60",
            "RedrivePolicy": json.dumps(
                {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": 5}
            ),
        },
    )["QueueUrl"]


class FilaSQS:
    def __init__(self, sqs, url: str):
        self.sqs = sqs
        self.url = url

    async def enviar(self, conversa: str, id_mensagem: str, mensagem: dict):
        await asyncio.to_thread(
            self.sqs.send_message,
            QueueUrl=self.url,
            MessageBody=json.dumps(mensagem),
            MessageGroupId=conversa,
            MessageDeduplicationId=id_mensagem,
        )

    async def receber(self) -> list[dict]:
        resposta = await asyncio.to_thread(
            self.sqs.receive_message,
            QueueUrl=self.url,
            MaxNumberOfMessages=10,
            WaitTimeSeconds=20,
            MessageSystemAttributeNames=["ApproximateReceiveCount", "MessageGroupId"],
        )
        return resposta.get("Messages", [])

    async def apagar(self, item: dict):
        await asyncio.to_thread(
            self.sqs.delete_message,
            QueueUrl=self.url,
            ReceiptHandle=item["ReceiptHandle"],
        )

    async def devolver(self, item: dict, segundos: int):
        await asyncio.to_thread(
            self.sqs.change_message_visibility,
            QueueUrl=self.url,
            ReceiptHandle=item["ReceiptHandle"],
            VisibilityTimeout=segundos,
        )


def criar_fila() -> FilaSQS | None:
    # No Mac (ElasticMQ): o endereço local cria as filas com credencial de mentira.
    if SQS_ENDPOINT_URL:
        sqs = boto3.client(
            "sqs",
            endpoint_url=SQS_ENDPOINT_URL,
            region_name=AWS_REGION,
            aws_access_key_id="teste",
            aws_secret_access_key="teste",
        )
        return FilaSQS(sqs, criar_filas_locais(sqs))

    # Na AWS: a fila já existe, e a credencial vem do IAM. O código nunca cria nada lá.
    if SQS_QUEUE_URL:
        return FilaSQS(boto3.client("sqs", region_name=AWS_REGION), SQS_QUEUE_URL)

    return None
